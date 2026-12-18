import { COPY } from "./copy";
import { esc, sheetProgress } from "./components";
import {
  landedTotals, totals, type ImportMode, type ImportPreview, type Landing, type PreviewEntry, type Tally,
} from "./import-plan";

export type ReadyModel = {
  files: string[]; destination: string; preview: ImportPreview; unreadable: string[];
};
export type ReceiptModel = {
  landing: Landing; importId: string; mode: ImportMode; receipted: boolean; tooBig: number;
  failure: { partial: boolean; message: string | null } | null;
};
export type QuietKind = "readonly" | "unsupported" | "error";

const line = (t: Tally): string => COPY.ui.sheet.countsLine(t.nodes, t.edges, t.documents);

function labelOf(e: PreviewEntry): string {
  if (e.edge) {
    const [from = "", type = "", to = ""] = e.edge.split("|");
    return `${from} · ${type} · ${to}`;
  }
  return e.title || e.id || "";
}

function entryHtml(state: "new" | "changed" | "skipped", e: PreviewEntry): string {
  const U = COPY.ui.sheet;
  const notes: string[] = [];
  if (state === "changed" && e.fields?.length) notes.push(U.changedFields(e.fields.join(", ")));
  if (state === "changed" && e.role_fields?.length) notes.push(U.roleFieldsChanged(e.role_fields.join(", ")));
  if (state === "skipped" && e.reason) notes.push(U.skipReason(e.reason));
  return `<div class="imp-item" data-state="${state}">
      <div class="list-row"><span class="title">${esc(labelOf(e))}</span><span class="meta">${esc(e.kind || "")}</span></div>
      ${notes.map((n) => `<p class="hint imp-note">${esc(n)}</p>`).join("")}
    </div>`;
}

function sectionHtml(state: "new" | "changed" | "skipped", name: string, total: number,
                     rows: PreviewEntry[], open: boolean): string {
  if (total <= 0) return "";
  const U = COPY.ui.sheet;
  return `<details class="imp-sec" data-sec="${state}"${open ? " open" : ""}>
      <summary><span>${esc(name)}</span><b>${total}</b></summary>
      <div class="sheet-list">${rows.map((e) => entryHtml(state, e)).join("")}</div>
      ${rows.length < total ? `<p class="hint">${esc(U.listCapNote(rows.length, total))}</p>` : ""}
    </details>`;
}

export function replaceCount(p: ImportPreview): number {
  return totals(p).changed;
}

export function readyHtml(m: ReadyModel): string {
  const U = COPY.ui.sheet;
  const p = m.preview;
  const t = totals(p);
  const first = m.files[0] ?? "";
  const fileLabel = m.files.length > 1 ? U.filesMore(first, m.files.length) : first;
  const note = t.new > 0 ? "" : t.changed > 0 ? U.nothingNewChanged : U.nothingNew;
  return `
    ${p.refused ? `<div class="error-banner" role="alert">${esc(U.refusedNote(p.refused.error))}</div>` : ""}
    <div class="sheet-spec" id="imp-spec">
      <div><span class="hint">${esc(U.specFile)}</span><b>${esc(fileLabel)}</b></div>
      <div data-row="new"><span class="hint">${esc(U.sectionNew)}</span><b>${esc(line(p.counts.new))}</b></div>
      <div data-row="changed"><span class="hint">${esc(U.sectionChanged)}</span><b>${esc(line(p.counts.changed))}</b></div>
      <div data-row="skipped"><span class="hint">${esc(U.sectionSkipped)}</span><b>${esc(line(p.counts.skipped))}</b></div>
    </div>
    <p class="hint imp-destination">${esc(m.destination)}</p>
    ${note ? `<p class="imp-nothing">${esc(note)}</p>` : ""}
    ${p.tooBig > 0 ? `<p class="hint">${esc(U.tooBigNote(p.tooBig))}</p>` : ""}
    ${m.unreadable.length ? `<p class="hint">${esc(U.unreadableNote(m.unreadable.join(", ")))}</p>` : ""}
    ${sectionHtml("new", U.sectionNew, t.new, p.new, false)}
    ${sectionHtml("changed", U.sectionChanged, t.changed, p.changed, true)}
    ${sectionHtml("skipped", U.sectionSkipped, t.skipped, p.skipped, false)}
    ${t.changed > 0 ? `<label class="list-row imp-confirm"><input type="checkbox" id="imp-replace-ok" />
      <span>${esc(U.replaceConfirm(t.changed))}</span></label>` : ""}
    <div id="sheet-result" role="status"></div>`;
}

export function footState(p: ImportPreview, ticked: boolean): { canAdd: boolean; showReplace: boolean; canReplace: boolean } {
  const t = totals(p);
  return { canAdd: t.new > 0 && !p.refused, showReplace: t.changed > 0 && !p.refused,
           canReplace: t.changed > 0 && ticked && !p.refused };
}

export const checkingHtml = (): string => sheetProgress(COPY.ui.sheet.previewing);

export function quietHtml(kind: QuietKind): string {
  const U = COPY.ui.sheet;
  if (kind === "readonly") return `<p class="hint imp-quiet" data-state="readonly">${esc(U.readOnlyNote)}</p>`;
  if (kind === "unsupported") return `<p class="hint imp-quiet" data-state="unsupported">${esc(U.unsupportedNote)}</p>`;
  return `<div class="error-banner" role="alert" data-state="error">${esc(U.previewFailed)}</div>`;
}

export function receiptHtml(r: ReceiptModel): string {
  const U = COPY.ui.sheet;
  const l = r.landing;
  const made = landedTotals(l);
  const failure = r.failure
    ? `<div class="error-banner" role="alert">${esc(r.failure.message || (r.failure.partial ? U.importPartial : U.importFailed))}</div>`
    : "";
  const heads = [made.created > 0 ? U.receiptAdded(made.created) : (made.replaced > 0 ? "" : U.receiptNone),
                 made.replaced > 0 ? U.receiptReplaced(made.replaced) : ""].filter(Boolean);
  const showReplaced = r.mode === "replace" || made.replaced > 0;
  return `${failure}
    ${r.failure && made.created + made.replaced === 0 ? "" : `
    ${heads.map((h) => `<p class="imp-head"><b>${esc(h)}</b></p>`).join("")}
    <div class="sheet-spec" id="imp-receipt">
      <div data-row="added"><span class="hint">${esc(U.receiptRowAdded)}</span><b>${esc(U.countsLine(l.nodes.created, l.edges.created, l.documents.created))}</b></div>
      ${showReplaced ? `<div data-row="replaced"><span class="hint">${esc(U.receiptRowReplaced)}</span><b>${esc(U.countsLine(l.nodes.replaced, l.edges.replaced, l.documents.replaced))}</b></div>` : ""}
      <div data-row="kept"><span class="hint">${esc(U.receiptRowKept)}</span><b>${l.skipped}</b></div>
      ${r.receipted ? `<div data-row="id"><span class="hint">${esc(U.receiptRowId)}</span><b><code class="imp-id">${esc(r.importId)}</code></b></div>` : ""}
    </div>
    ${r.receipted ? `<p class="hint">${esc(U.receiptIdHint)}</p>` : ""}
    ${l.replayed > 0 ? `<p class="hint">${esc(U.receiptReplayed)}</p>` : ""}
    ${r.tooBig > 0 ? `<p class="hint">${esc(U.tooBigNote(r.tooBig))}</p>` : ""}
    <p class="hint imp-noundo">${esc(U.noUndo)}</p>`}
    <div id="sheet-ties-slot"></div>
    <div id="sheet-extract-slot"></div>`;
}

export function replaceWarningHtml(where: string): string {
  const U = COPY.ui.sheet;
  return `<p class="imp-warn" role="alert"><b>${esc(U.replaceWarn(where))}</b></p>
    <p class="hint">${esc(U.replaceWarnNote)}</p>`;
}
