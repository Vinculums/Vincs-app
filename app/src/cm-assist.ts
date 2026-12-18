import type { EditorView } from "@codemirror/view";
import { esc } from "./components";
import { pushLayer } from "./keys";

type MentionHit = { id: string; title: string; domain: string };
export type MentionOpts = {
  search: (q: string) => Promise<{ hits: MentionHit[]; note: string }>;
  create: (q: string) => Promise<string | null>;
  createLabel: (q: string) => string;
  noneLabel: string;
};
export type SelectionOpts = {
  label: string;
  actions: { key: string; label: string }[];
  run: (key: string, text: string) => void;
};

export const MENTION_RE = /\[\[([^[\]\n]{0,60})$/;

export class MentionMenu {
  dom: HTMLElement;
  open = false;
  private from = 0;
  private q = "";
  private hits: MentionHit[] = [];
  private note = "";
  private sel = 0;
  private seq = 0;
  private timer = 0;
  private layer: (() => void) | null = null;
  constructor(private view: EditorView, private o: MentionOpts) {
    this.dom = document.createElement("div");
    this.dom.className = "cm-assist-menu";
    this.dom.setAttribute("role", "listbox");
    this.dom.hidden = true;
    document.body.appendChild(this.dom);
  }
  update(from: number, q: string) {
    this.from = from;
    if (q === this.q && this.open) return;
    this.q = q;
    window.clearTimeout(this.timer);
    if (!q.trim()) { this.hits = []; this.show(); return; }
    this.timer = window.setTimeout(() => void this.search(q), 180);
    this.show();
  }
  private async search(q: string) {
    const mine = ++this.seq;
    const got = await this.o.search(q).catch(() => ({ hits: [], note: "" }));
    if (mine !== this.seq || !this.open) return;
    this.hits = got.hits;
    this.note = got.note;
    this.sel = 0;
    this.render();
  }
  private rows(): { label: string; sub: string; hit?: MentionHit }[] {
    const out: { label: string; sub: string; hit?: MentionHit }[] =
      this.hits.map((h) => ({ label: h.title, sub: h.domain, hit: h }));
    if (this.q.trim()) out.push({ label: this.o.createLabel(this.q.trim()), sub: "" });
    return out;
  }
  private show() {
    const c = this.view.coordsAtPos(this.from);
    if (!c) { this.hide(); return; }
    this.open = true;
    this.dom.style.left = `${Math.round(c.left)}px`;
    this.dom.style.top = `${Math.round(c.bottom + 4)}px`;
    this.render();
    this.dom.hidden = false;
    this.layer ??= pushLayer({ menu: true, alive: () => this.open && this.dom.isConnected, escape: () => this.hide() });
  }
  private render() {
    const rows = this.rows();
    this.sel = Math.min(this.sel, Math.max(rows.length - 1, 0));
    const empty = (this.note ? `<p class="cm-assist-note">${esc(this.note)}</p>` : "")
      + (this.q.trim() && !this.hits.length
        ? `<p class="cm-assist-note">${esc(this.o.noneLabel)}</p>` : "");
    this.dom.innerHTML = empty + rows.map((r, i) =>
      `<div class="cm-assist-row${i === this.sel ? " sel" : ""}${r.hit ? "" : " cm-assist-create"}"
        role="option" aria-selected="${i === this.sel}" data-i="${i}">
        <span class="cm-assist-name">${esc(r.label)}</span>${
        r.sub ? `<span class="cm-assist-sub">${esc(r.sub)}</span>` : ""}</div>`).join("");
    this.dom.querySelectorAll<HTMLElement>(".cm-assist-row").forEach((el) =>
      el.addEventListener("mousedown", (e) => { e.preventDefault(); void this.choose(Number(el.dataset.i)); }));
  }
  move(d: number) {
    const n = this.rows().length;
    if (!this.open || !n) return;
    this.sel = (this.sel + d + n) % n;
    this.render();
  }
  hide() {
    this.open = false; this.q = ""; this.hits = []; this.note = ""; this.dom.hidden = true;
    this.layer?.(); this.layer = null;
  }
  async choose(i = this.sel) {
    const row = this.rows()[i];
    if (!this.open || !row) return;
    const typed = `[[${this.q}`;
    const from = this.from;
    this.hide();
    const title = row.hit ? row.hit.title : await this.o.create(typed.slice(2).trim());
    if (!this.view.dom.isConnected) return;
    if (!title) { this.view.focus(); return; }
    const doc = this.view.state.doc;
    if (doc.sliceString(from, from + typed.length) !== typed) return;
    this.view.dispatch({
      changes: { from, to: from + typed.length, insert: title },
      selection: { anchor: from + title.length },
    });
    this.view.focus();
  }
  destroy() { window.clearTimeout(this.timer); this.dom.remove(); }
}

export class SelectionBar {
  dom: HTMLElement;
  private text = "";
  constructor(private o: SelectionOpts) {
    this.dom = document.createElement("div");
    this.dom.className = "cm-selbar";
    this.dom.setAttribute("role", "toolbar");
    this.dom.setAttribute("aria-label", o.label);
    this.dom.hidden = true;
    this.dom.innerHTML = o.actions.map((a) =>
      `<button type="button" data-k="${esc(a.key)}">${esc(a.label)}</button>`).join("");
    this.dom.addEventListener("mousedown", (e) => e.preventDefault());
    this.dom.querySelectorAll<HTMLElement>("button").forEach((b) =>
      b.addEventListener("click", () => {
        const t = this.text;
        this.hide();
        this.o.run(b.dataset.k || "", t);
      }));
    document.body.appendChild(this.dom);
  }
  showAt(text: string, rect: { left: number; right: number; top: number; bottom: number }) {
    this.text = text.trim();
    if (!this.text) { this.hide(); return; }
    this.dom.hidden = false;
    const w = this.dom.offsetWidth, h = this.dom.offsetHeight;
    const x = Math.max(8, Math.min((rect.left + rect.right) / 2 - w / 2, window.innerWidth - w - 8));
    const y = rect.top - h - 6 > 8 ? rect.top - h - 6 : rect.bottom + 6;
    this.dom.style.left = `${Math.round(x)}px`;
    this.dom.style.top = `${Math.round(y)}px`;
  }
  hide() { this.dom.hidden = true; this.text = ""; }
  destroy() { this.dom.remove(); }
}
