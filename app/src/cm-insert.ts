import { EditorView } from "@codemirror/view";
import { logError } from "./api";
import { esc } from "./components";
import { pushLayer } from "./keys";

export type InsertBlock = {
  key: string;
  label: string;
  glyph: string;
  hint: string;
  text: string | ((rows: number, cols: number) => string);
  caret?: number | ((rows: number, cols: number) => number);
  prefix?: boolean;
  spaced?: boolean;
  table?: boolean;
  aliases?: string;
};

export type FormatKey = "bold" | "italic" | "strike" | "code" | "link";
export type InsertLabels = {
  blocks: string; format: string;
  cut: string; copy: string; paste: string;
  formats: Record<FormatKey, string>;
  tableSize: (rows: number, cols: number) => string;
  linkText: string;
};
export type InsertOpts = { blocks: InsertBlock[]; labels: InsertLabels };

const LINE_PREFIX = /^(\s*)(#{1,6}\s+|>\s?|[-*+]\s+\[[ xX]\]\s+|[-*+]\s+|\d+[.)]\s+)?/;

export function insertBlock(view: EditorView, b: InsertBlock,
                            size: [number, number] = [3, 3], replaceLine = false): void {
  const st = view.state;
  const line = st.doc.lineAt(st.selection.main.head);
  const empty = replaceLine || !line.text.trim();

  if (b.prefix && !empty) {
    const m = LINE_PREFIX.exec(line.text)!;
    const from = line.from + m[1].length, to = from + (m[2]?.length ?? 0);
    const ins = String(typeof b.text === "string" ? b.text : "");
    view.dispatch({
      changes: { from, to, insert: ins },
      selection: { anchor: line.to - (to - from) + ins.length },
      scrollIntoView: true, userEvent: "input",
    });
    view.focus();
    return;
  }

  const body = typeof b.text === "function" ? b.text(...size) : b.text;
  const caretIn = typeof b.caret === "function" ? b.caret(...size) : b.caret ?? body.length;
  let from: number, to: number, pre = "", post = "";
  if (empty) { from = line.from; to = line.to; }
  else { from = to = line.to; pre = "\n"; }
  if (b.spaced) {
    const above = empty ? (line.number > 1 ? st.doc.line(line.number - 1).text : "") : line.text;
    if (above.trim()) pre += "\n";
    const below = line.number < st.doc.lines ? st.doc.line(line.number + 1).text : null;
    if (below === null || below.trim()) post = "\n";
    if (below !== null && below.trim()) post += "\n";
  }
  view.dispatch({
    changes: { from, to, insert: pre + body + post },
    selection: { anchor: from + pre.length + caretIn },
    scrollIntoView: true, userEvent: "input",
  });
  view.focus();
}

const MARKS: Record<Exclude<FormatKey, "link">, string> = {
  bold: "**", italic: "*", strike: "~~", code: "`",
};

export type FormatEdit = {
  changes: { from: number; to: number; insert: string }[]; anchor: number; head: number;
};

export function formatEdit(slice: (from: number, to: number) => string, from: number, to: number,
                           key: FormatKey, linkText = "text"): FormatEdit {
  const sel = slice(from, to);
  if (key === "link") {
    const text = sel || linkText;
    const url = "https://";
    const a = sel ? from + text.length + 3 : from + 1;
    return { changes: [{ from, to, insert: `[${text}](${url})` }],
             anchor: a, head: sel ? a + url.length : a + text.length };
  }
  const m = MARKS[key];
  const wrapped = slice(Math.max(0, from - m.length), from) === m && slice(to, to + m.length) === m
    && !(key === "italic" && (slice(from - 2, from) === "**" || slice(to, to + 2) === "**"));
  if (wrapped) {
    return { changes: [{ from: from - m.length, to: from, insert: "" }, { from: to, to: to + m.length, insert: "" }],
             anchor: from - m.length, head: to - m.length };
  }
  return { changes: [{ from, to, insert: m + sel + m }], anchor: from + m.length, head: to + m.length };
}

export function applyFormat(view: EditorView, key: FormatKey, linkText = "text"): void {
  const st = view.state;
  const { from, to } = st.selection.main;
  const e = formatEdit((a, b) => st.sliceDoc(a, b), from, to, key, linkText);
  view.dispatch({ changes: e.changes, selection: { anchor: e.anchor, head: e.head }, userEvent: "input" });
  view.focus();
}

export function tableMarkdown(rows: number, cols: number, head: (i: number) => string): string {
  const r = (cells: string[]) => `| ${cells.join(" | ")} |`;
  const out = [r(Array.from({ length: cols }, (_, i) => head(i + 1))),
               r(Array.from({ length: cols }, () => "---"))];
  for (let i = 0; i < Math.max(1, rows - 1); i++) out.push(r(Array.from({ length: cols }, () => " ")));
  return out.join("\n");
}

export function tableCaret(rows: number, cols: number, head: (i: number) => string): number {
  const lines = tableMarkdown(rows, cols, head).split("\n");
  return lines[0].length + 1 + lines[1].length + 1 + 2;
}

const GRID_COLS = 8, GRID_ROWS = 8;

export class InsertMenu {
  private dom: HTMLElement;
  private rows: HTMLElement[] = [];
  private sel = 0;
  private grid: [number, number] = [3, 3];
  private onAway = (e: Event) => { if (!this.dom.contains(e.target as Node)) this.hide(); };
  private onWheel = (e: Event) => { if (!this.dom.contains(e.target as Node)) this.hide(); };
  open = false;
  private layer: (() => void) | null = null;

  constructor(private view: EditorView, private opts: InsertOpts) {
    this.dom = document.createElement("div");
    this.dom.className = "cm-insert";
    this.dom.setAttribute("role", "menu");
    this.dom.tabIndex = -1;
    this.dom.hidden = true;
    this.dom.addEventListener("keydown", (e) => this.key(e));
    this.dom.addEventListener("mousedown", (e) => {
      if (!(e.target as HTMLElement).closest("input")) e.preventDefault();
    });
    document.body.appendChild(this.dom);
  }

  show(at: { x: number; y: number }, mode: { clipboard: boolean }) {
    const L = this.opts.labels;
    const { from, to } = this.view.state.selection.main;
    const hasSel = to > from;
    const fmt = (["bold", "italic", "strike", "code", "link"] as FormatKey[]);
    const glyph: Record<FormatKey, string> = { bold: "B", italic: "I", strike: "S", code: "</>", link: "↗" };
    const parts: string[] = [];
    if (hasSel) {
      parts.push(`<div class="cm-ins-sec">${esc(L.format)}</div><div class="cm-ins-fmt">${
        fmt.map((k) => `<button type="button" class="cm-ins-fbtn cm-ins-f-${k}" data-fmt="${k}"
          aria-label="${esc(L.formats[k])}" data-tip="${esc(L.formats[k])}">${esc(glyph[k])}</button>`).join("")}</div>`);
    }
    parts.push(`<div class="cm-ins-sec">${esc(L.blocks)}</div>`);
    parts.push(this.opts.blocks.map((b, i) => `<button type="button" class="cm-ins-row" role="menuitem"
        data-i="${i}"${b.table ? ' aria-haspopup="true"' : ""}>
        <span class="cm-ins-glyph" aria-hidden="true">${esc(b.glyph)}</span>
        <span class="cm-ins-label">${esc(b.label)}</span>
        <span class="cm-ins-hint" aria-hidden="true">${b.table ? "›" : esc(b.hint)}</span></button>`).join(""));
    if (mode.clipboard) {
      parts.push(`<div class="cm-ins-sep" role="separator"></div>`);
      const clip = [
        hasSel ? `<button type="button" class="cm-ins-row" role="menuitem" data-clip="cut"><span class="cm-ins-glyph" aria-hidden="true"></span><span class="cm-ins-label">${esc(L.cut)}</span><span class="cm-ins-hint">Ctrl+X</span></button>` : "",
        hasSel ? `<button type="button" class="cm-ins-row" role="menuitem" data-clip="copy"><span class="cm-ins-glyph" aria-hidden="true"></span><span class="cm-ins-label">${esc(L.copy)}</span><span class="cm-ins-hint">Ctrl+C</span></button>` : "",
        `<button type="button" class="cm-ins-row" role="menuitem" data-clip="paste"><span class="cm-ins-glyph" aria-hidden="true"></span><span class="cm-ins-label">${esc(L.paste)}</span><span class="cm-ins-hint">Ctrl+V</span></button>`,
      ];
      parts.push(clip.join(""));
    }
    parts.push(`<div class="cm-ins-grid" hidden>
      <div class="cm-ins-cells" style="--gc:${GRID_COLS}">${
        Array.from({ length: GRID_ROWS * GRID_COLS }, (_, i) =>
          `<span class="cm-ins-cell" data-r="${Math.floor(i / GRID_COLS) + 1}" data-c="${i % GRID_COLS + 1}"></span>`).join("")}</div>
      <div class="cm-ins-gridlabel"></div></div>`);
    this.dom.innerHTML = parts.join("");
    this.rows = [...this.dom.querySelectorAll<HTMLElement>(".cm-ins-row")];
    this.wire();
    this.dom.hidden = false;
    this.open = true;
    this.layer ??= pushLayer({ menu: true, alive: () => this.open && this.dom.isConnected, escape: () => this.hide(true) });
    this.place(at);
    this.focusRow(0);
    document.addEventListener("mousedown", this.onAway, true);
    window.addEventListener("wheel", this.onWheel, { capture: true, passive: true });
    window.addEventListener("resize", this.hideNow);
  }

  private hideNow = () => this.hide();

  hide(refocus = false) {
    if (!this.open) return;
    this.open = false;
    this.dom.hidden = true;
    this.layer?.();
    this.layer = null;
    document.removeEventListener("mousedown", this.onAway, true);
    window.removeEventListener("wheel", this.onWheel, true);
    window.removeEventListener("resize", this.hideNow);
    if (refocus) this.view.focus();
  }

  destroy() { this.hide(); this.dom.remove(); }

  private place(at: { x: number; y: number }) {
    const pad = 8;
    const r = this.dom.getBoundingClientRect();
    const x = Math.min(at.x, window.innerWidth - r.width - pad);
    const y = at.y + r.height + pad > window.innerHeight ? Math.max(pad, at.y - r.height) : at.y;
    this.dom.style.left = `${Math.max(pad, Math.round(x))}px`;
    this.dom.style.top = `${Math.round(y)}px`;
  }

  private wire() {
    this.dom.querySelectorAll<HTMLElement>("[data-fmt]").forEach((b) => b.addEventListener("click", () => {
      this.hide();
      applyFormat(this.view, b.dataset.fmt as FormatKey, this.opts.labels.linkText);
    }));
    this.rows.forEach((row, n) => {
      row.addEventListener("mouseenter", () => this.focusRow(n));
      row.addEventListener("click", () => this.choose(n));
    });
    const grid = this.dom.querySelector<HTMLElement>(".cm-ins-grid")!;
    grid.querySelectorAll<HTMLElement>(".cm-ins-cell").forEach((c) => {
      c.addEventListener("mouseenter", () => this.setGrid(Number(c.dataset.r), Number(c.dataset.c)));
      c.addEventListener("click", () => this.chooseTable());
    });
  }

  private tableIndex() { return this.opts.blocks.findIndex((b) => b.table); }

  private focusRow(n: number) {
    this.sel = n;
    this.rows.forEach((r, i) => r.classList.toggle("on", i === n));
    this.rows[n]?.focus({ preventScroll: true });
    const grid = this.dom.querySelector<HTMLElement>(".cm-ins-grid")!;
    const row = this.rows[n];
    const isTable = !!row && Number(row.dataset.i) === this.tableIndex();
    grid.hidden = !isTable;
    if (isTable) {
      this.setGrid(...this.grid);
      const m = this.dom.getBoundingClientRect();
      const rr = row.getBoundingClientRect();
      const gw = grid.offsetWidth, gh = grid.offsetHeight;
      const right = m.right + 6 + gw <= window.innerWidth - 8;
      grid.style.left = `${Math.round(right ? m.right + 6 : m.left - 6 - gw)}px`;
      grid.style.top = `${Math.round(Math.min(rr.top - 8, window.innerHeight - gh - 8))}px`;
    }
  }

  private setGrid(r: number, c: number) {
    this.grid = [r, c];
    this.dom.querySelectorAll<HTMLElement>(".cm-ins-cell").forEach((cell) => {
      cell.classList.toggle("on", Number(cell.dataset.r) <= r && Number(cell.dataset.c) <= c);
    });
    const lab = this.dom.querySelector<HTMLElement>(".cm-ins-gridlabel");
    if (lab) lab.textContent = this.opts.labels.tableSize(r, c);
  }

  private chooseTable() {
    const i = this.tableIndex();
    if (i < 0) return;
    this.hide();
    insertBlock(this.view, this.opts.blocks[i], this.grid);
  }

  private choose(n = this.sel) {
    const row = this.rows[n];
    if (!row) return;
    const clip = row.dataset.clip;
    if (clip) { this.hide(); void this.clipboard(clip); return; }
    const b = this.opts.blocks[Number(row.dataset.i)];
    if (!b) return;
    this.hide();
    insertBlock(this.view, b, b.table ? this.grid : undefined);
  }

  private async clipboard(kind: string) {
    const v = this.view;
    const { from, to } = v.state.selection.main;
    try {
      if (kind === "paste") {
        const t = await navigator.clipboard.readText();
        v.dispatch({ changes: { from, to, insert: t }, selection: { anchor: from + t.length }, userEvent: "input.paste" });
      } else {
        await navigator.clipboard.writeText(v.state.sliceDoc(from, to));
        if (kind === "cut") v.dispatch({ changes: { from, to }, userEvent: "delete.cut" });
      }
    } catch (e) { logError("cm-insert.clipboard", e); }
    v.focus();
  }

  private key(e: KeyboardEvent) {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); this.hide(true); return; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const d = e.key === "ArrowDown" ? 1 : -1;
      this.focusRow((this.sel + d + this.rows.length) % this.rows.length);
      return;
    }
    const onTable = Number(this.rows[this.sel]?.dataset.i) === this.tableIndex();
    if (onTable && (e.key === "ArrowRight" || e.key === "ArrowLeft")) {
      e.preventDefault();
      const [r, c] = this.grid;
      this.setGrid(r, Math.min(GRID_COLS, Math.max(1, c + (e.key === "ArrowRight" ? 1 : -1))));
      return;
    }
    if (e.key === "Enter") { e.preventDefault(); this.choose(); return; }
    if (e.key === "Tab") { e.preventDefault(); this.hide(true); }
  }
}

export function filterBlocks(blocks: InsertBlock[], q: string): InsertBlock[] {
  const t = q.trim().toLowerCase();
  if (!t) return blocks;
  const rank = (b: InsertBlock) => {
    const words = `${b.label} ${b.key} ${b.aliases ?? ""}`.toLowerCase();
    if (b.label.toLowerCase().startsWith(t) || b.key.startsWith(t)) return 0;
    if (words.split(/\s+/).some((w) => w.startsWith(t))) return 1;
    return words.includes(t) ? 2 : -1;
  };
  return blocks.map((b, i) => ({ b, r: rank(b), i })).filter((x) => x.r >= 0)
    .sort((x, y) => x.r - y.r || x.i - y.i).map((x) => x.b);
}
