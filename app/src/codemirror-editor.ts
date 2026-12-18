import {
  EditorState, Facet, RangeSetBuilder, StateEffect, StateField,
} from "@codemirror/state";
import {
  EditorView, keymap, Decoration, ViewPlugin, WidgetType,
  type DecorationSet, type ViewUpdate,
} from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, isolateHistory, redo, undo } from "@codemirror/commands";
import { fillMath, fillMermaid } from "./rich-blocks";
import { markdown, markdownLanguage } from "@codemirror/lang-markdown";
import { syntaxTree } from "@codemirror/language";
import { MentionMenu, SelectionBar, MENTION_RE,
         type MentionOpts, type SelectionOpts } from "./cm-assist";
import { esc } from "./components";
import { pushLayer } from "./keys";
import { InsertMenu, applyFormat, filterBlocks, formatEdit, insertBlock,
         type FormatKey, type InsertBlock, type InsertOpts } from "./cm-insert";
import { addRow, isDelimLine, setCell, splitCells, tableRows } from "./cm-table";

export type CmHandle = {
  getValue: () => string;
  setValue: (text: string) => void;
  focus: () => void;
  destroy: () => void;
  setHighlights: (ranges: { char_start: number; char_end: number }[]) => void;
  scrollToHighlight: () => void;
  scrollToOffset: (pos: number, align?: "center" | "start") => void;
  lineTop: (pos: number) => number;
  openInsert: (at: { x: number; y: number }) => void;
};

type Tok = { re: RegExp; cls: string };
const INLINE: Tok[] = [
  { re: /`([^`]+)`/g, cls: "cm-r-code" },
  { re: /~~([^~\n]+)~~/g, cls: "cm-r-strike" },
  { re: /\*\*([^*\n]+)\*\*/g, cls: "cm-r-strong" },
  { re: /(?<![*])\*([^*\n]+)\*(?![*])/g, cls: "cm-r-em" },
  { re: /\[\[([^\]\n]+)\]\]/g, cls: "cm-r-doclink" },
  { re: /\[([^\]\n]+)\]\(([^)\n]+)\)/g, cls: "cm-r-link" },
];

const WIKI_RE = /\[\[([^\]\n]+)\]\]/g;
const MDLINK_RE = /\[([^\]\n]+)\]\(([^)\n]+)\)/g;

const HEADING = /^(#{1,6})\s+/;
const QUOTE = /^>\s?/;
const BULLET = /^(\s*)([-*])\s+/;
const TASK = /^(\s*)([-*+])\s+\[([ xX])\]\s/;
const HR = /^(-{3,}|\*{3,})\s*$/;

const TABLE_ROW = /^\s*\|/;
const TABLE_DELIM = /^[\s|:-]+$/;

const FM_MAX_LINES = 100;

const fmLabel = Facet.define<string, string>({ combine: (v) => v[0] ?? "Properties" });

type CellKeys = { save: () => void; linkText?: string };
const cellKeys = Facet.define<CellKeys, CellKeys | null>({ combine: (v) => v[0] ?? null });

const fmToggle = StateEffect.define<boolean>();
const fmOpen = StateField.define<boolean>({
  create: () => false,
  update(v, tr) {
    for (const e of tr.effects) if (e.is(fmToggle)) return e.value;
    return v;
  },
});

function frontmatterRange(state: EditorState): { from: number; to: number; body: string } | null {
  if (state.doc.lines < 2 || state.doc.line(1).text.trim() !== "---") return null;
  const first = state.doc.line(1);
  const last = Math.min(state.doc.lines, FM_MAX_LINES);
  for (let n = 2; n <= last; n++) {
    const line = state.doc.line(n);
    const t = line.text.trim();
    if (t === "---" || t === "...")
      return { from: first.from, to: line.to,
               body: state.doc.sliceString(first.to + 1, line.from) };
  }
  return null;
}

function fmSummary(body: string): string {
  const out: string[] = [];
  for (const line of body.split("\n")) {
    const m = /^([A-Za-z0-9_-]+)\s*:\s*(.*)$/.exec(line);
    if (m && m[2].trim()) out.push(`${m[1]}: ${m[2].trim()}`);
  }
  return out.join(" · ");
}

class FmWidget extends WidgetType {
  constructor(readonly label: string, readonly summary: string, readonly open: boolean) { super(); }
  eq(o: FmWidget) {
    return o.label === this.label && o.summary === this.summary && o.open === this.open;
  }
  toDOM(view: EditorView) {
    const el = document.createElement("div");
    el.className = `cm-r-fm${this.open ? " cm-r-fm-open" : ""}`;
    el.setAttribute("role", "button");
    el.setAttribute("aria-expanded", this.open ? "true" : "false");
    el.tabIndex = 0;
    el.innerHTML =
      `<span class="cm-r-fm-cap">${this.open ? "▾" : "▸"} ${esc(this.label)}</span>`
      + (this.open ? "" : `<span class="cm-r-fm-sum">${esc(this.summary)}</span>`);
    const toggle = (e: Event) => {
      e.preventDefault();
      view.dispatch({ effects: fmToggle.of(!this.open) });
    };
    el.addEventListener("mousedown", toggle);
    el.addEventListener("keydown", (e) => {
      const k = (e as KeyboardEvent).key;
      if (k === "Enter" || k === " ") toggle(e);
    });
    return el;
  }
  ignoreEvent() { return false; }
}


function cellHtml(raw: string): string {
  return esc(raw)
    .replace(/`([^`]+)`/g, '<code class="cm-r-code">$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(?<!\*)\*([^*]+)\*(?!\*)/g, "<em>$1</em>")
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, "<u>$1</u>");
}

const cellAlign = (spec: string): string =>
  /^:-+:$/.test(spec) ? "center" : /^-+:$/.test(spec) ? "right"
    : /^:-+$/.test(spec) ? "left" : "";

function tableHtml(src: string, edit: boolean): string {
  const rows = tableRows(src);
  if (!rows.length) return "";
  const lines = src.split("\n");
  const delim = lines.find((l, i) => i > rows[0].line && l.trim() && isDelimLine(l));
  const align = delim ? splitCells(delim).map((c) => cellAlign(c.replace(/\s/g, ""))) : [];
  const cols = rows[0].cells.length;
  const cell = (t: string, r: number, i: number, tag: "th" | "td") =>
    `<${tag} data-r="${r}" data-c="${i}"${edit ? ' contenteditable="plaintext-only" spellcheck="false"' : ""}`
    + `${align[i] ? ` style="text-align:${align[i]}"` : ""}>${cellHtml(t)}</${tag}>`;
  const row = (cells: string[], r: number, tag: "th" | "td") =>
    Array.from({ length: Math.max(cols, cells.length) }, (_, i) => cell(cells[i] ?? "", r, i, tag)).join("");
  const head = row(rows[0].cells, 0, "th");
  const body = rows.slice(1).map((x, k) => `<tr>${row(x.cells, k + 1, "td")}</tr>`).join("");
  return `<table class="cm-r-tbl"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

const tableSrc = new WeakMap<HTMLElement, string>();
const pendingCell = new WeakMap<EditorView, { r: number; c: number }>();

const cellOf = (el: EventTarget | null): HTMLElement | null =>
  el instanceof Element ? el.closest<HTMLElement>("[data-r][data-c]") : null;

const rawCell = (src: string, r: number, c: number): string => tableRows(src)[r]?.cells[c] ?? "";

function focusCell(wrap: HTMLElement, r: number, c: number): void {
  const rows = wrap.querySelectorAll("tr").length;
  const el = wrap.querySelector<HTMLElement>(`[data-r="${Math.min(r, rows - 1)}"][data-c="${c}"]`);
  if (!el) return;
  el.focus();
  const sel = el.ownerDocument.getSelection();
  if (sel) { sel.selectAllChildren(el); sel.collapseToEnd(); }
}

class TableWidget extends WidgetType {
  constructor(readonly src: string, readonly edit: boolean) { super(); }
  eq(o: TableWidget) { return o.src === this.src && o.edit === this.edit; }
  toDOM(view: EditorView) {
    const wrap = document.createElement("div");
    wrap.className = "cm-r-tablewrap";
    wrap.innerHTML = tableHtml(this.src, this.edit);
    tableSrc.set(wrap, this.src);
    if (this.edit) {
      wireTable(wrap, view);
      const want = pendingCell.get(view);
      if (want) {
        pendingCell.delete(view);
        requestAnimationFrame(() => focusCell(wrap, want.r, want.c));
      }
    }
    return wrap;
  }
  updateDOM(dom: HTMLElement, view: EditorView) {
    if (!this.edit || !dom.querySelector("[contenteditable]")) return false;
    const rows = tableRows(this.src);
    const trs = dom.querySelectorAll("tr");
    if (trs.length !== rows.length) return false;
    for (let r = 0; r < rows.length; r++) {
      if (trs[r].children.length !== Math.max(rows[0].cells.length, rows[r].cells.length)) return false;
    }
    tableSrc.set(dom, this.src);
    pendingCell.delete(view);
    const active = dom.ownerDocument.activeElement;
    dom.querySelectorAll<HTMLElement>("[data-r][data-c]").forEach((el) => {
      const raw = rawCell(this.src, +el.dataset.r!, +el.dataset.c!);
      if (el === active) { if (el.textContent !== raw) el.textContent = raw; }
      else el.innerHTML = cellHtml(raw);
    });
    return true;
  }
  ignoreEvent(e: Event) { return this.edit && !!cellOf(e.target); }
}

const keyLetter = (e: KeyboardEvent): string =>
  /^[a-z]$/i.test(e.key) ? e.key.toLowerCase()
    : /^Key[A-Z]$/.test(e.code) ? e.code.slice(3).toLowerCase() : "";

const CELL_FORMATS: Record<string, FormatKey> = { b: "bold", i: "italic", k: "link", "shift-x": "strike" };

function cellSelection(el: HTMLElement): [number, number] {
  const sel = el.ownerDocument.getSelection();
  const len = (el.textContent ?? "").length;
  if (!sel || !sel.anchorNode || !sel.focusNode || !el.contains(sel.anchorNode) || !el.contains(sel.focusNode))
    return [len, len];
  const at = (node: Node, off: number) => {
    const r = el.ownerDocument.createRange();
    r.setStart(el, 0);
    r.setEnd(node, off);
    return r.toString().length;
  };
  const a = at(sel.anchorNode, sel.anchorOffset), b = at(sel.focusNode, sel.focusOffset);
  return [Math.min(a, b), Math.max(a, b)];
}

function wireTable(wrap: HTMLElement, view: EditorView): void {
  const write = (next: string, userEvent: string) => {
    const cur = tableSrc.get(wrap) ?? "";
    if (next === cur) return;
    const from = view.posAtDOM(wrap);
    view.dispatch({ changes: { from, to: from + cur.length, insert: next }, userEvent,
                    annotations: userEvent === "input" ? isolateHistory.of("full") : undefined });
  };
  wrap.addEventListener("focusin", (e) => {
    const el = cellOf(e.target);
    if (el) el.textContent = rawCell(tableSrc.get(wrap) ?? "", +el.dataset.r!, +el.dataset.c!);
  });
  wrap.addEventListener("focusout", (e) => {
    const el = cellOf(e.target);
    if (el) el.innerHTML = cellHtml(rawCell(tableSrc.get(wrap) ?? "", +el.dataset.r!, +el.dataset.c!));
  });
  wrap.addEventListener("input", (e) => {
    const el = cellOf(e.target);
    if (!el) return;
    write(setCell(tableSrc.get(wrap) ?? "", +el.dataset.r!, +el.dataset.c!, el.textContent ?? ""), "input.type");
  });
  wrap.addEventListener("keydown", (e) => {
    const el = cellOf(e.target);
    if (!el || e.isComposing) return;
    const r = +el.dataset.r!, c = +el.dataset.c!;
    const src = tableSrc.get(wrap) ?? "";
    const rows = tableRows(src).length, cols = tableRows(src)[0]?.cells.length ?? 0;
    const mod = e.metaKey || e.ctrlKey;
    const key = keyLetter(e);
    const hist = (cmd: typeof undo) => { e.preventDefault(); pendingCell.set(view, { r, c }); cmd(view); };
    if (mod && key === "z") { hist(e.shiftKey ? redo : undo); return; }
    if (mod && key === "y") { hist(redo); return; }
    if (mod && !e.altKey && !e.shiftKey && key === "a") {
      e.preventDefault();
      el.ownerDocument.getSelection()?.selectAllChildren(el);
      return;
    }
    const keys = view.state.facet(cellKeys);
    if (mod && !e.altKey && !e.shiftKey && key === "s") {
      e.preventDefault();
      keys?.save();
      return;
    }
    const fmt = mod && !e.altKey ? CELL_FORMATS[(e.shiftKey ? "shift-" : "") + key] : undefined;
    if (fmt) {
      e.preventDefault();
      const text = el.textContent ?? "";
      const [from, to] = cellSelection(el);
      const ed = formatEdit((a, b) => text.slice(Math.max(0, a), Math.max(0, b)), from, to, fmt, keys?.linkText);
      let next = text;
      for (const ch of [...ed.changes].sort((x, y) => y.from - x.from))
        next = next.slice(0, ch.from) + ch.insert + next.slice(ch.to);
      el.textContent = next;
      write(setCell(src, r, c, next), "input");
      const node = el.firstChild ?? el, max = (el.textContent ?? "").length;
      el.ownerDocument.getSelection()?.setBaseAndExtent(node, Math.min(ed.anchor, max), node, Math.min(ed.head, max));
      return;
    }
    const go = (nr: number, nc: number) => {
      e.preventDefault();
      if (nr >= rows) {
        pendingCell.set(view, { r: nr, c: nc });
        write(addRow(src), "input");
        return;
      }
      if (nr >= 0) focusCell(wrap, nr, nc);
    };
    if (e.key === "Tab") {
      const i = r * cols + c + (e.shiftKey ? -1 : 1);
      go(Math.floor(i / cols), ((i % cols) + cols) % cols);
    } else if (e.key === "Enter") go(r + 1, c);
    else if (e.key === "Escape") {
      e.preventDefault();
      view.focus();
      view.dispatch({ selection: { anchor: view.posAtDOM(wrap) } });
    }
  });
  wrap.addEventListener("beforeinput", (e) => {
    if (cellOf(e.target) && e.inputType.startsWith("format")) e.preventDefault();
  });
  wrap.addEventListener("paste", (e) => {
    if (!cellOf(e.target)) return;
    e.preventDefault();
    const text = (e.clipboardData?.getData("text/plain") ?? "").replace(/\r?\n/g, " ");
    if (e.target instanceof Node) e.target.ownerDocument?.execCommand("insertText", false, text);
  });
}

class RichWidget extends WidgetType {
  constructor(readonly kind: "math" | "mermaid", readonly src: string,
              readonly preview = false) { super(); }
  eq(o: RichWidget) { return o.kind === this.kind && o.src === this.src && o.preview === this.preview; }
  toDOM(view: EditorView) {
    const el = document.createElement("div");
    el.className = (this.kind === "math" ? "md-math" : "md-mermaid") + (this.preview ? " cm-r-preview" : "");
    const filled = this.kind === "math" ? fillMath(el, this.src, true) : fillMermaid(el, this.src);
    void filled.then(() => view.requestMeasure());
    if (!this.preview && view.state.facet(EditorView.editable)) {
      el.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        const at = view.posAtDOM(el), st = view.state;
        const blk = st.field(blockLayer, false)?.ranges.find((r) => r.from <= at && at <= r.to);
        if (!blk) return;
        const line = st.doc.lineAt(blk.from);
        const one = line.to >= blk.to;
        const anchor = one ? blk.from + line.text.indexOf("$$") + 2 : Math.min(line.to + 1, blk.to);
        view.focus();
        view.dispatch({ selection: { anchor }, scrollIntoView: true });
      });
    }
    return el;
  }
  ignoreEvent(e: Event) { return e.type === "mousedown" && !this.preview; }
}

function mathRanges(state: EditorState): { from: number; to: number }[] {
  const out: { from: number; to: number }[] = [];
  const doc = state.doc;
  let inFence = false;
  for (let n = 1, open = -1; n <= doc.lines; n++) {
    const line = doc.line(n);
    const t = line.text.trim();
    if (t.startsWith("```")) { inFence = !inFence; continue; }
    if (inFence) continue;
    if (open < 0) {
      if (!t.startsWith("$$")) continue;
      if (t.length > 4 && t.endsWith("$$")) { out.push({ from: line.from, to: line.to }); continue; }
      open = line.from;
    } else if (t.endsWith("$$")) { out.push({ from: open, to: line.to }); open = -1; }
  }
  return out;
}

type Blocks = { deco: DecorationSet; ranges: { from: number; to: number }[] };

function buildBlocks(state: EditorState): Blocks {
  const parts: { from: number; to: number; deco: Decoration }[] = [];
  const ranges: { from: number; to: number }[] = [];
  const editable = state.facet(EditorView.editable);
  const sel = state.selection;

  const fm = frontmatterRange(state);
  if (fm) {
    ranges.push({ from: fm.from, to: fm.to });
    const open = state.field(fmOpen, false) ?? false;
    const w = new FmWidget(state.facet(fmLabel), fmSummary(fm.body), open);
    parts.push(open
      ? { from: fm.from, to: fm.from,
          deco: Decoration.widget({ widget: w, side: -1, block: true }) }
      : { from: fm.from, to: fm.to,
          deco: Decoration.replace({ widget: w, block: true }) });
  }

  syntaxTree(state).iterate({ enter: (n) => {
    if (n.name !== "Table") return undefined;
    const t = { from: n.from, to: n.to };
    if (fm && t.from < fm.to) return false;
    if (editable && sel.ranges.some((r) => r.from <= t.to && t.from <= r.to)) return false;
    ranges.push(t);
    parts.push({ from: t.from, to: t.to, deco: Decoration.replace({
      widget: new TableWidget(state.doc.sliceString(t.from, t.to), editable), block: true }) });
    return false;
  } });

  syntaxTree(state).iterate({ enter: (n) => {
    if (n.name !== "FencedCode") return undefined;
    const head = state.doc.lineAt(n.from).text.trim();
    if (!/^```+\s*mermaid\s*$/i.test(head)) return false;
    const body = state.doc.sliceString(state.doc.lineAt(n.from).to + 1,
                                       state.doc.lineAt(n.to).from).replace(/\n$/, "");
    if (editable && sel.ranges.some((r) => r.from <= n.to && n.from <= r.to)) {
      parts.push({ from: n.to, to: n.to, deco: Decoration.widget({
        widget: new RichWidget("mermaid", body, true), block: true, side: 1 }) });
      return false;
    }
    ranges.push({ from: n.from, to: n.to });
    parts.push({ from: n.from, to: n.to, deco: Decoration.replace({
      widget: new RichWidget("mermaid", body), block: true }) });
    return false;
  } });
  for (const m of mathRanges(state)) {
    if (ranges.some((r) => r.from <= m.from && m.to <= r.to)) continue;
    const tex = state.doc.sliceString(m.from, m.to)
      .replace(/^\s*[$][$]/, "").replace(/[$][$]\s*$/, "").trim();
    if (editable && sel.ranges.some((r) => r.from <= m.to && m.from <= r.to)) {
      parts.push({ from: m.to, to: m.to, deco: Decoration.widget({
        widget: new RichWidget("math", tex, true), block: true, side: 1 }) });
      continue;
    }
    ranges.push(m);
    parts.push({ from: m.from, to: m.to, deco: Decoration.replace({
      widget: new RichWidget("math", tex), block: true }) });
  }

  parts.sort((a, b) => a.from - b.from || a.to - b.to);
  const builder = new RangeSetBuilder<Decoration>();
  for (const p of parts) builder.add(p.from, p.to, p.deco);
  return { deco: builder.finish(), ranges };
}

const blockLayer = StateField.define<Blocks>({
  create: (state) => buildBlocks(state),
  update(v, tr) {
    const selChanged = !tr.startState.selection.eq(tr.state.selection);
    const toggled = tr.effects.some((e) => e.is(fmToggle));
    if (!tr.docChanged && !selChanged && !toggled) return v;
    return buildBlocks(tr.state);
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.deco),
});

function lineDecos(text: string, base: number,
                   out: { from: number; to: number; deco: Decoration }[]): void {
  if (TABLE_ROW.test(text)) {
    if (TABLE_DELIM.test(text) && text.includes("--")) {
      out.push({ from: base, to: base + text.length, deco: Decoration.replace({}) });
      out.push({ from: base, to: base, deco: Decoration.line({ class: "cm-r-table cm-r-table-delim" }) });
    } else {
      out.push({ from: base, to: base, deco: Decoration.line({ class: "cm-r-table" }) });
    }
    return;
  }
  const h = HEADING.exec(text);
  if (h) {
    out.push({ from: base, to: base + h[0].length, deco: Decoration.replace({}) });
    out.push({ from: base, to: base,
      deco: Decoration.line({ class: `cm-r-h cm-r-h${h[1].length}` }) });
  } else if (QUOTE.test(text)) {
    const q = QUOTE.exec(text)!;
    out.push({ from: base, to: base + q[0].length, deco: Decoration.replace({}) });
    out.push({ from: base, to: base, deco: Decoration.line({ class: "cm-r-quote" }) });
  } else if (HR.test(text)) {
    out.push({ from: base, to: base + text.length,
      deco: Decoration.replace({ widget: new HrWidget() }) });
    return;
  } else if (TASK.test(text)) {
    const t = TASK.exec(text)!;
    const markFrom = base + t[1].length;
    const done = t[3] !== " ";
    out.push({ from: markFrom, to: base + t[0].length,
      deco: Decoration.replace({ widget: new TaskWidget(done) }) });
    if (done) out.push({ from: base, to: base, deco: Decoration.line({ class: "cm-r-done" }) });
  } else {
    const b = BULLET.exec(text);
    if (b) {
      const markFrom = base + b[1].length;
      out.push({ from: markFrom, to: markFrom + b[2].length + 1,
        deco: Decoration.replace({ widget: new BulletWidget() }) });
    }
  }
  const occupied: Array<[number, number]> = [];
  const overlaps = (s: number, e: number) =>
    occupied.some(([a, b]) => s < b && a < e);
  for (const { re, cls } of INLINE) {
    re.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = re.exec(text))) {
      const s = base + m.index, e = s + m[0].length;
      if (overlaps(s, e)) continue;
      const innerStart = s + m[0].indexOf(m[1]);
      const innerEnd = innerStart + m[1].length;
      out.push({ from: s, to: innerStart, deco: Decoration.replace({}) });
      out.push({ from: innerStart, to: innerEnd, deco: Decoration.mark({ class: cls }) });
      out.push({ from: innerEnd, to: e, deco: Decoration.replace({}) });
      occupied.push([s, e]);
    }
  }
}

class HrWidget extends WidgetType {
  toDOM() { const el = document.createElement("span"); el.className = "cm-r-hr"; return el; }
}
class TaskWidget extends WidgetType {
  constructor(readonly done: boolean) { super(); }
  eq(o: TaskWidget) { return o.done === this.done; }
  toDOM() {
    const el = document.createElement("span");
    el.className = `cm-r-task${this.done ? " on" : ""}`;
    el.setAttribute("role", "checkbox");
    el.setAttribute("aria-checked", String(this.done));
    return el;
  }
  ignoreEvent() { return false; }
}
class BulletWidget extends WidgetType {
  toDOM() { const el = document.createElement("span"); el.className = "cm-r-bullet"; el.textContent = "· "; return el; }
}

function buildDecorations(view: EditorView): DecorationSet {
  try {
    return buildDecorationsUnsafe(view);
  } catch {
    return Decoration.none;
  }
}

function buildDecorationsUnsafe(view: EditorView): DecorationSet {
  const parts: { from: number; to: number; deco: Decoration }[] = [];
  const state = view.state;
  const sel = state.selection;
  const activeLines = new Set<number>();
  const editable = state.facet(EditorView.editable);
  if (editable && view.hasFocus) for (const r of sel.ranges) {
    let l = state.doc.lineAt(r.from).number;
    const last = state.doc.lineAt(r.to).number;
    for (; l <= last; l++) activeLines.add(l);
  }

  const blocks = state.field(blockLayer, false)?.ranges ?? [];
  const covered = (from: number, to: number) =>
    blocks.some((b) => from < b.to && b.from < to);

  for (const { from, to } of view.visibleRanges) {
    let pos = from;
    while (pos <= to) {
      const line = state.doc.lineAt(pos);
      if (!activeLines.has(line.number) && line.length > 0 && !covered(line.from, line.to))
        lineDecos(line.text, line.from, parts);
      pos = line.to + 1;
    }
  }
  parts.sort((a, b) => a.from - b.from || a.to - b.to);
  const builder = new RangeSetBuilder<Decoration>();
  for (const p of parts) builder.add(p.from, p.to, p.deco);
  return builder.finish();
}

const setHl = StateEffect.define<{ from: number; to: number }[]>();
const hlMark = Decoration.mark({ class: "cm-r-hl" });
const highlightField = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(deco, tr) {
    deco = deco.map(tr.changes);
    for (const e of tr.effects) {
      if (!e.is(setHl)) continue;
      const b = new RangeSetBuilder<Decoration>();
      const len = tr.state.doc.length;
      for (const r of e.value.slice().sort((x, y) => x.from - y.from)) {
        const from = Math.max(0, Math.min(r.from, len));
        const to = Math.max(from, Math.min(r.to, len));
        if (to > from) b.add(from, to, hlMark);
      }
      deco = b.finish();
    }
    return deco;
  },
  provide: (f) => EditorView.decorations.from(f),
});

const livePreview = ViewPlugin.fromClass(class {
  decorations: DecorationSet;
  constructor(view: EditorView) { this.decorations = buildDecorations(view); }
  update(u: ViewUpdate) {
    const toggled = u.transactions.some((t) => t.effects.some((e) => e.is(fmToggle)));
    if (u.docChanged || u.selectionSet || u.viewportChanged || u.focusChanged || toggled)
      this.decorations = buildDecorations(u.view);
  }
}, { decorations: (v) => v.decorations });

class SlashMenu {
  dom: HTMLElement;
  items: InsertBlock[] = [];
  sel = 0;
  open = false;
  private layer: (() => void) | null = null;
  constructor(private view: EditorView, private list: InsertBlock[]) {
    this.dom = document.createElement("div");
    this.dom.className = "cm-slash-menu cm-insert";
    this.dom.hidden = true;
    document.body.appendChild(this.dom);
  }
  show(lineFrom: number, query: string) {
    const was = this.open;
    this.items = filterBlocks(this.list, query);
    if (!this.items.length) { this.hide(); return; }
    this.sel = was ? Math.min(this.sel, this.items.length - 1) : 0;
    const c = this.view.coordsAtPos(lineFrom);
    if (!c) { this.hide(); return; }
    this.open = true;
    this.render();
    this.dom.hidden = false;
    this.layer ??= pushLayer({ menu: true, alive: () => this.open && this.dom.isConnected, escape: () => this.hide() });
    const h = this.dom.offsetHeight;
    const below = c.bottom + 4 + h < window.innerHeight;
    this.dom.style.left = `${Math.round(c.left)}px`;
    this.dom.style.top = `${Math.round(below ? c.bottom + 4 : c.top - h - 4)}px`;
  }
  render() {
    this.dom.innerHTML = this.items.map((b, i) => `<div class="cm-ins-row${i === this.sel ? " on" : ""}" data-i="${i}">
        <span class="cm-ins-glyph" aria-hidden="true">${esc(b.glyph)}</span>
        <span class="cm-ins-label">${esc(b.label)}</span>
        <span class="cm-ins-hint" aria-hidden="true">${esc(b.hint)}</span></div>`).join("");
    this.dom.querySelectorAll<HTMLElement>(".cm-ins-row").forEach((el) => {
      el.addEventListener("mousedown", (e) => { e.preventDefault(); this.choose(Number(el.dataset.i)); });
    });
    this.dom.querySelector(".cm-ins-row.on")?.scrollIntoView({ block: "nearest" });
  }
  move(d: number) { if (!this.open) return; this.sel = (this.sel + d + this.items.length) % this.items.length; this.render(); }
  hide() { this.open = false; this.dom.hidden = true; this.layer?.(); this.layer = null; }
  choose(i = this.sel) {
    if (!this.open) return;
    const it = this.items[i]; if (!it) return;
    this.hide();
    insertBlock(this.view, it, [3, 3], true);
  }
  destroy() { this.dom.remove(); }
}

export function mountEditor(el: HTMLElement, opts: {
  initial: string; onChange: (text: string) => void; onSave: () => void;
  caret?: number;
  insert?: InsertOpts;
  readOnly?: boolean;
  fmLabel?: string;
  onDocLink?: (docId: string) => void;
  onUrl?: (url: string) => void;
  mention?: MentionOpts;
  selection?: SelectionOpts;
}): CmHandle {
  let slash: SlashMenu | null = null;
  let inserter: InsertMenu | null = null;
  let touched = false;
  let mention: MentionMenu | null = null;
  let selbar: SelectionBar | null = null;
  const view = new EditorView({
    parent: el,
    state: EditorState.create({
      doc: opts.initial,
      ...(opts.caret === undefined ? {} : { selection: { anchor: Math.min(opts.caret, opts.initial.length) } }),
      extensions: [
        history(),
        keymap.of([
          { key: "ArrowDown", stopPropagation: true, run: () => { if (mention?.open) { mention.move(1); return true; } return false; } },
          { key: "ArrowUp", stopPropagation: true, run: () => { if (mention?.open) { mention.move(-1); return true; } return false; } },
          { key: "Enter", stopPropagation: true, run: () => { if (mention?.open) { void mention.choose(); return true; } return false; } },
          { key: "Tab", stopPropagation: true, run: () => { if (mention?.open) { void mention.choose(); return true; } return false; } },
          { key: "Escape", stopPropagation: true, run: () => { if (mention?.open) { mention.hide(); return true; } return false; } },
        ]),
        keymap.of([
          { key: "ArrowDown", run: () => { if (slash?.open) { slash.move(1); return true; } return false; } },
          { key: "ArrowUp", run: () => { if (slash?.open) { slash.move(-1); return true; } return false; } },
          { key: "Enter", run: () => { if (slash?.open) { slash.choose(); return true; } return false; } },
          { key: "Escape", run: () => { if (slash?.open) { slash.hide(); return true; } return false; } },
        ]),
        keymap.of([
          { key: "Mod-s", preventDefault: true, run: () => { opts.onSave(); return true; } },
          { key: "Mod-b", preventDefault: true, run: (v) => { applyFormat(v, "bold"); return true; } },
          { key: "Mod-i", preventDefault: true, run: (v) => { applyFormat(v, "italic"); return true; } },
          { key: "Mod-k", preventDefault: true, run: (v) => {
            applyFormat(v, "link", opts.insert?.labels.linkText); return true; } },
          { key: "Mod-Shift-x", preventDefault: true, run: (v) => { applyFormat(v, "strike"); return true; } },
          ...defaultKeymap, ...historyKeymap,
        ]),
        markdown({ base: markdownLanguage }),
        fmOpen,
        fmLabel.of(opts.fmLabel ?? "Properties"),
        cellKeys.of({ save: opts.onSave, linkText: opts.insert?.labels.linkText }),
        blockLayer,
        livePreview,
        highlightField,
        EditorView.editable.of(!opts.readOnly),
        EditorView.domEventHandlers({
          contextmenu: (e, v) => {
            if (!inserter || e.shiftKey) return false;
            e.preventDefault();
            const pos = v.posAtCoords({ x: e.clientX, y: e.clientY });
            const s = v.state.selection.main;
            if (pos != null && (s.empty || pos < s.from || pos > s.to))
              v.dispatch({ selection: { anchor: pos } });
            touched = true;
            inserter.show({ x: e.clientX, y: e.clientY }, { clipboard: true });
            return true;
          },
          focus: () => { touched = true; return false; },
          mousedown: (e, v) => {
            if (e.button !== 0) return false;
            const box = (e.target as HTMLElement).closest?.(".cm-r-task");
            if (box) {
              if (!v.state.facet(EditorView.editable)) return false;
              e.preventDefault();
              const line = v.state.doc.lineAt(v.posAtDOM(box));
              const t = TASK.exec(line.text);
              if (!t) return true;
              const at = line.from + t[0].indexOf("[") + 1;
              v.dispatch({ changes: { from: at, to: at + 1, insert: t[3] === " " ? "x" : " " },
                           userEvent: "input" });
              return true;
            }
            const pos = v.posAtCoords({ x: e.clientX, y: e.clientY });
            if (pos == null) return false;
            const line = v.state.doc.lineAt(pos);
            const at = pos - line.from;
            const mod = e.metaKey || e.ctrlKey;
            const onCursorLine =
              v.state.doc.lineAt(v.state.selection.main.head).number === line.number;
            const hit = (re: RegExp) => {
              re.lastIndex = 0;
              for (let m = re.exec(line.text); m; m = re.exec(line.text))
                if (at >= m.index && at <= m.index + m[0].length) return m;
              return null;
            };
            const wiki = opts.onDocLink ? hit(WIKI_RE) : null;
            if (wiki && (mod || !onCursorLine)) {
              e.preventDefault();
              opts.onDocLink!(wiki[1].trim());
              return true;
            }
            if (!mod || !opts.onUrl) return false;
            const md = hit(MDLINK_RE);
            const url = md?.[2].trim() || "";
            if (!/^https?:\/\//i.test(url)) return false;
            e.preventDefault();
            opts.onUrl(url);
            return true;
          },
        }),
        EditorView.lineWrapping,
        EditorView.updateListener.of((u) => {
          if (u.docChanged) opts.onChange(view.state.doc.toString());
          if (slash && (u.docChanged || u.selectionSet)) {
            const sel = u.state.selection.main;
            const line = u.state.doc.lineAt(sel.head);
            const m = /^\/([^\s/]{0,24})$/.exec(line.text);
            if (sel.empty && m && sel.head === line.to && (u.docChanged || slash.open)) slash.show(line.from, m[1]);
            else slash.hide();
          }
          if (mention && (u.docChanged || u.selectionSet)) {
            const sel = u.state.selection.main;
            const line = u.state.doc.lineAt(sel.head);
            const m = sel.empty ? MENTION_RE.exec(line.text.slice(0, sel.head - line.from)) : null;
            if (m && (u.docChanged || mention.open)) mention.update(line.from + m.index, m[1]);
            else mention.hide();
          }
          if (selbar && u.selectionSet && !u.docChanged) {
            const sel = u.state.selection.main;
            if (sel.empty) selbar.hide();
            else if (u.view.hasFocus) {
              const a = u.view.coordsAtPos(sel.from), b = u.view.coordsAtPos(sel.to);
              if (a && b) selbar.showAt(u.state.sliceDoc(sel.from, sel.to),
                { left: Math.min(a.left, b.left), right: Math.max(a.right, b.right),
                  top: Math.min(a.top, b.top), bottom: Math.max(a.bottom, b.bottom) });
            }
          } else if (selbar && u.docChanged) selbar.hide();
        }),
        EditorView.theme({
          "&": { backgroundColor: "transparent", fontSize: "0.92em" },
          ".cm-content": { fontFamily: "inherit", padding: "4px 2px", caretColor: "hsl(var(--ring))" },
          "&.cm-focused": { outline: "none" },
          ".cm-r-h": { fontWeight: "700" },
          ".cm-r-h1": { fontSize: "1.5em" }, ".cm-r-h2": { fontSize: "1.3em" },
          ".cm-r-h3": { fontSize: "1.15em" }, ".cm-r-h4": { fontSize: "1.05em" },
          ".cm-r-strong": { fontWeight: "700" },
          ".cm-r-em": { fontStyle: "italic" },
          ".cm-r-strike": { textDecoration: "line-through" },
          ".cm-r-code": { fontFamily: "ui-monospace, monospace", opacity: "0.85" },
          ".cm-r-link": { textDecoration: "underline" },
          ".cm-r-doclink": { textDecoration: "underline", cursor: "pointer" },
          ".cm-r-quote": { opacity: "0.72", borderLeft: "2px solid hsl(var(--border))", paddingLeft: "8px" },
          ".cm-r-bullet": { opacity: "0.6" },
          ".cm-r-hr": { display: "inline-block", width: "100%", borderTop: "1px solid hsl(var(--border))", verticalAlign: "middle" },
          ".cm-r-hl": { textDecoration: "underline", textUnderlineOffset: "2px", textDecorationThickness: "1px" },
          "&:not(.cm-focused) .cm-cursor": { display: "none" },
        }),
      ],
    }),
  });
  if (opts.insert?.blocks.length && !opts.readOnly) {
    slash = new SlashMenu(view, opts.insert.blocks);
    inserter = new InsertMenu(view, opts.insert);
  }
  if (opts.mention && !opts.readOnly) mention = new MentionMenu(view, opts.mention);
  if (opts.selection) {
    const bar = selbar = new SelectionBar(opts.selection);
    view.dom.addEventListener("mouseup", () => window.setTimeout(() => {
      const s = window.getSelection();
      if (!s || s.isCollapsed || !s.rangeCount || !view.dom.contains(s.anchorNode)) { bar.hide(); return; }
      const r = s.getRangeAt(0).getBoundingClientRect();
      bar.showAt(s.toString(), r);
    }, 0));
    view.dom.addEventListener("focusout", () => window.setTimeout(() => {
      if (!view.dom.contains(document.activeElement)) bar.hide();
    }, 150));
    view.scrollDOM.addEventListener("scroll", () => bar.hide(), { passive: true });
  }
  let hl: { char_start: number; char_end: number }[] = [];
  const scrollTo = (pos: number, align: "center" | "start" = "center") => {
    const at = Math.max(0, Math.min(pos, view.state.doc.length));
    view.dispatch({ effects: EditorView.scrollIntoView(at, { y: align, yMargin: 72 }) });
  };
  return {
    getValue: () => view.state.doc.toString(),
    setValue: (text) => view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } }),
    focus: () => view.focus(),
    destroy: () => { slash?.destroy(); inserter?.destroy(); mention?.destroy(); selbar?.destroy(); view.destroy(); },
    setHighlights: (ranges) => {
      hl = ranges;
      view.dispatch({ effects: setHl.of(ranges.map((r) => ({ from: r.char_start, to: r.char_end }))) });
    },
    scrollToHighlight: () => {
      const first = hl.slice().sort((a, b) => a.char_start - b.char_start)[0];
      if (first) scrollTo(first.char_start);
    },
    scrollToOffset: scrollTo,
    lineTop: (pos) => {
      const at = Math.max(0, Math.min(pos, view.state.doc.length));
      return view.lineBlockAt(at).top + view.documentTop;
    },
    openInsert: (at) => {
      if (!inserter) return;
      if (!touched) {
        view.dispatch({ selection: { anchor: view.state.doc.length } });
        touched = true;
      }
      inserter.show(at, { clipboard: false });
    },
  };
}
