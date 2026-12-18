import { accountMode, api, cfg, IN_SHELL, shellInvoke, WEB, type PackProgress, type Scope } from "./api";
import { toBytes } from "./packfile";
import { applyExtract, previewExtract } from "./doc-import";
import { titlesOfItems } from "./import-ties";
import { mountTies } from "./import-ties-view";
import {
  applyItems, combinePreviews, importDestination, previewItems, readImportItems,
  type ApplyResult, type ImportItem, type ItemPreview,
} from "./import-flow";
import { classifyFailure, landedTotals, newImportId, type ImportMode } from "./import-plan";
import { checkingHtml, footState, quietHtml, readyHtml, receiptHtml, replaceWarningHtml, type QuietKind } from "./import-sheet-view";
import { keptDocs, standaloneDocs } from "./share-docs";
import { shareMerges } from "./share-merges";
import { COPY } from "./copy";
import { docTitle } from "./doc-title";
import { esc, openSheet, sheetActions, sheetProgress } from "./components";
import { loaderTrack, setTrack } from "./vinc-loaders.js";

function specRows(c: Record<string, number>, scopeLabel: string): string {
  const S = COPY.ui.sheet;
  return `
    <div class="sheet-spec">
      <div><span class="hint">${S.specScope}</span><b>${esc(scopeLabel)}</b></div>
      <div><span class="hint">${S.specConcepts}</span><b>${c.concepts ?? 0}</b></div>
      <div><span class="hint">${S.specRecords}</span><b>${c.records ?? 0}</b></div>
      <div><span class="hint">${S.specDecisions}</span><b>${c.decisions ?? 0}</b></div>
      <div><span class="hint">${S.specLinks}</span><b>${c.edges ?? 0}</b></div>
      <div><span class="hint">${S.specDocs}</span><b>${c.documents ?? 0}</b></div>
      <div><span class="hint">${S.specFormat}</span><b>.vincpack</b></div>
    </div>`;
}

function recount(
  nodes: any[], edges: any[], docs: any[], prev: Record<string, number>,
): Record<string, number> {
  return {
    ...prev,
    concepts: nodes.filter((n) => n.type === "concept").length,
    records: nodes.filter((n) => n.type === "record" || n.type === "episode").length,
    decisions: nodes.filter((n) => n.type === "decision").length,
    edges: edges.length,
    documents: docs.length,
  };
}

function packDoneTexts(c: Record<string, number>, where: string): string[] {
  const U = COPY.ui.sheet;
  const concepts = c.concepts ?? 0;
  const records = c.records ?? 0;
  const decisions = c.decisions ?? 0;
  const docs = c.documents ?? 0;
  if (concepts + records + decisions + docs === 0) return [U.destNone(where)];
  const out: string[] = [];
  if (concepts > 0) out.push(U.destDone(concepts, where));
  if (records > 0) out.push(U.destDoneRecords(records));
  if (decisions > 0) out.push(U.destDoneDecisions(decisions));
  if (docs > 0) out.push(U.destDoneDocs(docs));
  return out;
}

export type ShareScope = { ids?: string[]; seed?: string; domain?: string; depth?: number };
export type ShareOpts = { from?: Scope; into?: Scope; intoLabel?: string };
export type SharePick = { out: any; keep: number; filename: string; scopeLabel: string } | null;

export async function renderSharePreview(host: HTMLElement, scope: ShareScope, opts: ShareOpts,
                                         onChange: (any: boolean) => void): Promise<() => SharePick> {
  const source = opts.from?.team === null ? "" : opts.from?.team ?? cfg.team;
  const spaceName = source || (accountMode() || WEB ? "personal" : "local");
  const pack = await api.share(cfg.owner, {
    ids: scope.ids?.join(","), seed: scope.seed, domain: scope.domain, depth: scope.depth,
  }, opts.from);
  if ((pack as { executed?: boolean }).executed === false && (pack as { note?: string }).note === "share_too_large") {
    host.innerHTML = `<p class="hint">${esc(COPY.ui.sheet.shareTooLarge(Number((pack as { limit?: number }).limit) || 0))}</p>`;
    onChange(false);
    return () => null;
  }
  const nodes: any[] = pack.fragment?.nodes || [];
  const unlinked = standaloneDocs(pack.documents, pack.doc_refs);
  const c = pack.manifest?.counts || {};
  const seedName = scope.seed
    ? nodes.find((n) => n.id === scope.seed)?.title || scope.seed.replace(/^[a-z]+:/, "")
    : "";
  const scopeLabel =
    scope.seed ? COPY.ui.sheet.scopeSeed(seedName, scope.depth ?? 2)
    : scope.domain ? scope.domain
    : scope.ids?.length ? COPY.ui.sheet.scopeSelection(scope.ids.length)
    : COPY.ui.sheet.scopeAll;
  host.innerHTML = `
    ${specRows(c, scopeLabel)}
    <div class="sheet-list">
      ${nodes.map((n, i) => `
        <label class="list-row" style="cursor:pointer">
          <input type="checkbox" checked data-i="${i}" />
          <span class="title">${esc(n.title)}</span><span class="meta">${esc(n.domain || n.type)}</span>
        </label>`).join("")}
      ${unlinked.map((d, i) => `
        <label class="list-row" style="cursor:pointer">
          <input type="checkbox" checked data-doc-i="${i}" />
          <span class="title">${esc(docTitle(d.title))}</span><span class="meta">${esc(COPY.ui.sheet.specDocs)}</span>
        </label>`).join("")}
      ${nodes.length || unlinked.length ? "" : `<p class="hint">${COPY.ui.sheet.nothing}</p>`}
    </div>
    <p class="hint">${COPY.ui.sheet.keepNote}</p>`;
  const anyChecked = () => !!host.querySelector("input[data-i]:checked, input[data-doc-i]:checked");
  host.querySelectorAll<HTMLInputElement>("input[data-i], input[data-doc-i]")
    .forEach((cb) => cb.addEventListener("change", () => onChange(anyChecked())));
  onChange(anyChecked());
  return () => {
    if (!anyChecked()) return null;
    const excluded = new Set([...host.querySelectorAll<HTMLInputElement>("input[data-i]")]
      .filter((cb) => !cb.checked).map((cb) => nodes[Number(cb.dataset.i)].id));
    const standalone = new Set([...host.querySelectorAll<HTMLInputElement>("input[data-doc-i]")]
      .filter((cb) => cb.checked).map((cb) => unlinked[Number(cb.dataset.docI)].doc_id as string));
    const keep = nodes.filter((n) => !excluded.has(n.id));
    const keepIds = new Set(keep.map((n) => n.id));
    const edges = (pack.fragment?.edges || []).filter((e: any) => keepIds.has(e.from) && keepIds.has(e.to));
    const docs = keptDocs(pack.documents, excluded, pack.doc_refs, keepIds, standalone);
    const out = { ...pack, fragment: { nodes: keep, edges },
      ...(pack.documents ? { documents: docs } : {}),
      manifest: { ...pack.manifest, counts: recount(keep, edges, docs, c) } };
    delete (out as any).executed;
    delete (out as any).doc_refs;
    return { out, keep: keep.length, scopeLabel,
             filename: packFilename(spaceName, scope.domain || scope.seed || "share") };
  };
}

export function sendSharePick(pick: NonNullable<SharePick>, opts: ShareOpts = {},
                              into?: { sheet: Sheet; life: SheetLife }): void {
  const life: SheetLife = into?.life ?? { onClose: () => {} };
  const sheet = into?.sheet ?? openSheet({ title: COPY.ui.sheet.shareTitle,
                                           subtitle: COPY.ui.sheet.shareSub,
                                           onClose: () => life.onClose() });
  if (opts.into) {
    if (!opts.into.team) { void copyToPersonal(sheet, life, pick.out, pick.keep); return; }
    confirmReplaceSend(sheet, life, pick.out, pick.keep, opts.into,
                       opts.intoLabel || COPY.ui.sheet.destTeam);
    return;
  }
  void chooseDestination(sheet, life, pick.out, pick.keep, pick.filename, pick.scopeLabel);
}

export async function openShareSheet(scope: ShareScope, opts: ShareOpts = {}) {
  const life: SheetLife = { onClose: () => {} };
  const sheet = openSheet({ title: COPY.ui.sheet.shareTitle,
                            subtitle: COPY.ui.sheet.shareSub,
                            onClose: () => life.onClose() });
  sheet.body.innerHTML = sheetProgress(COPY.ui.sheet.preparing);
  sheet.foot.innerHTML = sheetActions(
    { id: "sheet-save", label: COPY.ui.sheet.save },
    { id: "sheet-cancel", label: COPY.ui.common.cancel });
  sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);
  const saveBtn = sheet.foot.querySelector<HTMLButtonElement>("#sheet-save")!;
  saveBtn.disabled = true;
  try {
    const collect = await renderSharePreview(sheet.body, scope, opts, (any) => { saveBtn.disabled = !any; });
    saveBtn.addEventListener("click", () => {
      const pick = collect();
      if (pick) sendSharePick(pick, opts, { sheet, life });
    });
  } catch {
    sheet.body.innerHTML = `<div class="error-banner">${COPY.packs.error}</div>`;
    sheet.foot.innerHTML = sheetActions({ id: "sheet-close", label: COPY.ui.common.cancel });
    sheet.foot.querySelector("#sheet-close")!.addEventListener("click", sheet.close);
  }
}

function packFilename(space: string, scope: string): string {
  const clean = (s: string) => s.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "-")
    .replace(/[. ]+$/, "").slice(0, 80) || "share";
  const date = new Date().toISOString().replace(/[:.]/g, "-");
  const suffix = Array.from(crypto.getRandomValues(new Uint8Array(8)),
    (n) => n.toString(16).padStart(2, "0")).join("");
  return `vinc-${clean(space)}-${clean(scope)}-${date}-${suffix}.vincpack`;
}

async function downloadPack(out: Record<string, unknown>, filename: string): Promise<string | null> {
  const bytes = await toBytes(out);
  if (IN_SHELL) {
    const invoke = await shellInvoke();
    if (!invoke) throw new Error("shell unavailable");
    return invoke<string | null>("save_pack_file", {
      filename, title: COPY.ui.sheet.destFile, bytes: Array.from(bytes),
    });
  }
  const blob = new Blob([bytes as BlobPart], { type: "application/zip" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
  return filename;
}

type Sheet = ReturnType<typeof openSheet>;
type Dest = { key: string; label: string; note: string; where: string;
              run: () => Promise<void> };

type Landed = { nodes: number; created: number; matched: number; skipped: number; conflicts: number; docs: number };

function landedOf(res: any, requested: number): Landed {
  const n = res?.merged?.nodes || {};
  const nodes = (n.created || 0) + (n.matched || 0);
  return {
    nodes,
    created: n.created || 0,
    matched: n.matched || 0,
    skipped: Math.max(0, requested - nodes),
    conflicts: (res?.id_conflicts || []).length,
    docs: res?.documents?.applied || 0,
  };
}

function landedTexts(l: Landed, where: string, counts?: Record<string, number>): string[] {
  const U = COPY.ui.sheet;
  const totals = [U.destCreated(l.created, where), U.destMerged(l.matched)];
  if (l.skipped === 0 && counts) {
    return [...totals, ...packDoneTexts({ ...counts, documents: l.docs }, where)];
  }
  const out = totals;
  if (l.conflicts > 0) out.push(U.destSkippedIds(l.conflicts));
  else if (l.skipped > 0) out.push(U.destSkippedOther(l.skipped));
  if (l.docs > 0) out.push(U.destDoneDocs(l.docs));
  return out;
}

function confirmReplaceSend(sheet: Sheet, life: SheetLife, out: any, requested: number,
                            scope: Scope, where: string): void {
  const U = COPY.ui.sheet;
  sheet.body.innerHTML = replaceWarningHtml(where);
  sheet.foot.innerHTML = sheetActions(
    { id: "sheet-replace-send", label: U.replaceSend, danger: true },
    { id: "sheet-cancel", label: COPY.ui.common.cancel });
  sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);
  sheet.foot.querySelector("#sheet-replace-send")!.addEventListener("click", () => {
    void sendToSpace(sheet, life, out, requested, scope, where);
  }, { once: true });
}

async function copyToPersonal(sheet: Sheet, life: SheetLife, out: any, requested: number): Promise<void> {
  const U = COPY.ui.sheet;
  let closed = false;
  life.onClose = () => { closed = true; };
  const retry = () => { void copyToPersonal(sheet, life, out, requested); };
  sheet.body.innerHTML = sheetProgress(U.destChecking);
  sheet.foot.innerHTML = sheetActions({ id: "sheet-cancel", label: COPY.ui.common.cancel });
  sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);
  try {
    const matches = await shareMerges(out.fragment?.nodes || [],
      (id) => api.nodeContext(cfg.owner, id, 0, { team: null }));
    if (closed) return;
    if (!matches.length) {
      await sendToSpace(sheet, life, out, requested, { team: null }, U.destPersonal);
      return;
    }
    sheet.body.innerHTML = `<p>${esc(U.destMergeTitle(matches.length))}</p>
      <p class="hint">${esc(U.destMergeNote)}</p>
      <div class="sheet-list">${matches.map((m) => `<div class="list-row">
        <span class="title">${esc(m.title)}</span></div>`).join("")}</div>`;
    sheet.foot.innerHTML = sheetActions(
      { id: "sheet-merge", label: U.destMergeConfirm },
      { id: "sheet-cancel", label: COPY.ui.common.cancel });
    sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);
    sheet.foot.querySelector("#sheet-merge")!.addEventListener("click", () => {
      void sendToSpace(sheet, life, out, requested, { team: null }, U.destPersonal);
    }, { once: true });
  } catch {
    if (closed) return;
    sheet.body.innerHTML = `<div class="error-banner">${esc(U.destCheckFailed)}</div>`;
    sheet.foot.innerHTML = sheetActions(
      { id: "sheet-retry", label: COPY.ui.lnb.retry },
      { id: "sheet-cancel", label: COPY.ui.common.cancel });
    sheet.foot.querySelector("#sheet-retry")!.addEventListener("click", retry, { once: true });
    sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);
  }
}

type SheetLife = { onClose: () => void };

const STAGES = ["nodes", "edges", "documents"] as const;

function mountGauges(host: HTMLElement, label: string): (p: PackProgress) => void {
  const U = COPY.ui.sheet;
  const names = { nodes: U.gaugeNodes, edges: U.gaugeLinks, documents: U.gaugeDocs };
  host.innerHTML = `
    <div class="sheet-progress">
      <p class="hint">${esc(label)}</p>
      ${STAGES.map((k) => `<div class="sheet-gauge" data-stage="${k}">${loaderTrack(names[k])}</div>`).join("")}
    </div>`;
  return (p) => {
    for (const k of STAGES) {
      const row = host.querySelector<HTMLElement>(`[data-stage="${k}"]`);
      if (!row) return;
      const total = p.total[k], done = p.done[k];
      setTrack(row, done, total, U.gaugeCount(done, total));
    }
  };

}

function transferToast(): { say: (text: string) => void; finish: (text: string) => void } {
  const el = document.createElement("div");
  el.className = "update-toast";
  el.setAttribute("role", "status");
  el.innerHTML = `<span class="update-msg"></span><span class="update-actions"></span>`;
  document.body.appendChild(el);
  const msg = el.querySelector<HTMLElement>(".update-msg")!;
  return {
    say: (text) => { msg.textContent = text; },
    finish: (text) => {
      msg.textContent = text;
      const b = document.createElement("button");
      b.className = "btn";
      b.textContent = COPY.ui.sheet.destClose;
      b.addEventListener("click", () => el.remove());
      el.querySelector(".update-actions")!.appendChild(b);
    },
  };
}

async function sendToSpace(sheet: Sheet, life: SheetLife, out: any, requested: number,
                           scope: Scope, where: string): Promise<void> {
  const U = COPY.ui.sheet;
  sheet.foot.innerHTML = "";
  const sum = (c: PackProgress["total"]) => c.nodes + c.edges + c.documents;
  const at: { show: (p: PackProgress) => void; last?: PackProgress;
              toast?: ReturnType<typeof transferToast> } =
    { show: mountGauges(sheet.body, U.destWorking) };
  life.onClose = () => {
    const toast = transferToast();
    at.toast = toast;
    at.show = (p) => toast.say(U.destBackground(sum(p.done), sum(p.total)));
    if (at.last) at.show(at.last);
  };
  const stay = (e: BeforeUnloadEvent) => e.preventDefault();
  addEventListener("beforeunload", stay);

  let lines: string[];
  let failed = false;
  try {
    const res = await api.importPack(out, cfg.owner, scope, (p) => { at.last = p; at.show(p); },
                                     { mode: "replace" });
    lines = landedTexts(landedOf(res, requested), where, out.manifest?.counts);
    if (res.too_big > 0) lines.push(U.destTooBig(res.too_big));
  } catch (e) {
    failed = true;
    lines = [(e as any)?.sent > 0 ? U.destPartial : U.destFailed];
  } finally {
    removeEventListener("beforeunload", stay);
    life.onClose = () => {};
  }
  if (at.toast) { at.toast.finish(lines.join(" ")); return; }
  sheet.body.innerHTML = failed
    ? `<div class="error-banner">${esc(lines[0]!)}</div>`
    : lines.map((t) => `<p class="hint">${esc(t)}</p>`).join("");
  sheet.foot.innerHTML = sheetActions({ id: "sheet-done", label: U.destClose });
  sheet.foot.querySelector("#sheet-done")!.addEventListener("click", sheet.close);
}

async function chooseDestination(
  sheet: Sheet, life: SheetLife, out: any, conceptCount: number, filename: string,
  scopeLabel: string, ask = false,
): Promise<void> {
  const U = COPY.ui.sheet;
  const dests: Dest[] = [];
  if (cfg.team) {
    dests.push({
      key: "personal", label: U.destPersonal, note: U.destPersonalNote, where: U.destPersonal,
      run: () => copyToPersonal(sheet, life, out, conceptCount),
    });
  }
  if (WEB) {
    dests.push({
      key: "community", label: U.destCommunity, note: U.destCommunityNote, where: U.destCommunity,
      run: () => publishToCommunity(sheet, out, life),
    });
  }
  dests.push({
    key: "file", label: U.destFile, note: U.destFileNote, where: U.destFile,
    run: async () => {
      let closed = false;
      life.onClose = () => { closed = true; };
      sheet.body.innerHTML = sheetProgress(U.destWorking);
      sheet.foot.innerHTML = "";
      try {
        const path = await downloadPack(out, filename);
        if (closed) return;
        if (!path) {
          await chooseDestination(sheet, life, out, conceptCount, filename, scopeLabel, true);
          return;
        }
        sheet.body.innerHTML = packDoneTexts(out.manifest?.counts || {}, U.destFile)
          .map((t) => `<p class="hint">${esc(t)}</p>`).join("")
          + `<p class="hint break-all"><code>${esc(path)}</code></p>`;
        sheet.foot.innerHTML = sheetActions({ id: "sheet-done", label: U.destClose });
        sheet.foot.querySelector("#sheet-done")!.addEventListener("click", sheet.close);
      } catch {
        if (closed) return;
        await chooseDestination(sheet, life, out, conceptCount, filename, scopeLabel, true);
        sheet.body.insertAdjacentHTML("afterbegin", `<div class="error-banner">${esc(U.destFailed)}</div>`);
      }
    },
  });

  if (dests.length === 1 && !ask) {
    await dests[0]!.run();
    return;
  }

  sheet.body.innerHTML = `
    ${specRows(out.manifest?.counts || {}, scopeLabel)}
    <p class="hint">${esc(U.destSub)}</p>
    <div class="dest-pick">
      ${dests.map((d) => `
        <button type="button" data-dest="${d.key}">
          <span class="title">${esc(d.label)}</span>
          <span class="meta">${esc(d.note)}</span>
        </button>`).join("")}
    </div>`;
  sheet.foot.innerHTML = sheetActions({ id: "sheet-cancel", label: COPY.ui.common.cancel });
  sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);

  for (const d of dests) {
    sheet.body.querySelector(`[data-dest="${d.key}"]`)!.addEventListener("click", () => {
      void d.run();
    }, { once: true });
  }
}

export async function publishToCommunity(sheet: Sheet, out: Record<string, unknown>, life: SheetLife = { onClose: () => {} }): Promise<void> {
  const U = COPY.ui.sheet;
  const controller = new AbortController(); let closed = false;
  life.onClose = () => { closed = true; controller.abort(); };
  sheet.body.innerHTML = sheetProgress(U.destCommunityOpening);
  sheet.foot.innerHTML = sheetActions({ id: "sheet-cancel", label: COPY.ui.common.cancel });
  const cancel = () => { life.onClose(); sheet.close(); };
  sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", cancel);
  try {
    if (!WEB) throw new Error("A same-origin web session is required");
    const response = await api.communityDestinations(controller.signal);
    const data = await response.json();
    if (closed || sheet.closed || !sheet.el.isConnected) return;
    if (!response.ok || data.features?.agents !== true || typeof data.draftActor !== "string" || !data.draftActor) throw new Error("Community sharing is unavailable");
    sessionStorage.setItem("vinc.community.draft.app-pack..", JSON.stringify({ at: Date.now(), actor: data.draftActor, pack: out }));
    window.location.assign("/community/share/");
  } catch {
    if (closed || sheet.closed || !sheet.el.isConnected) return;
    sheet.body.innerHTML = `<p class="error-banner" role="alert">${esc(U.destCommunityRetainFailed)}</p>`;
    sheet.foot.innerHTML = sheetActions({ id: "sheet-retry", label: COPY.accountMode.retry }, { id: "sheet-file", label: U.destFile }, { id: "sheet-cancel", label: COPY.ui.common.cancel });
    sheet.foot.querySelector("#sheet-retry")!.addEventListener("click", () => { void publishToCommunity(sheet, out, life); });
    sheet.foot.querySelector("#sheet-file")!.addEventListener("click", () => { void downloadPack(out, "community-share.vincpack"); });
    sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", cancel);
  }
}

export type ImportOpts = {
  owner?: string;
  extractOffer?: boolean;
  unreadable?: string[];
  onApplied?: (r: ApplyResult) => void;
  onDone?: (res: any) => void;
};

export async function openImportPreview(items: ImportItem[], opts: ImportOpts = {}): Promise<void> {
  const U = COPY.ui.sheet;
  const owner = opts.owner ?? cfg.owner;
  const life: SheetLife = { onClose: () => {} };
  const sheet = openSheet({ title: COPY.ui.sheet.importTitle, subtitle: U.importSub, onClose: () => life.onClose() });
  const cancelled = () => sheet.closed === true;
  const closeOnly = () => {
    sheet.foot.innerHTML = sheetActions({ id: "sheet-cancel", label: COPY.ui.common.cancel });
    sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);
  };
  const quiet = (kind: QuietKind) => {
    sheet.body.innerHTML = quietHtml(kind);
    if (kind !== "error") { closeOnly(); return; }
    sheet.foot.innerHTML = sheetActions(
      { id: "sheet-retry", label: COPY.ui.lnb.retry },
      { id: "sheet-cancel", label: COPY.ui.common.cancel });
    sheet.foot.querySelector("#sheet-retry")!.addEventListener("click", () => void run(), { once: true });
    sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);
  };

  const ready = (previews: ItemPreview[], destination: string) => {
    const preview = combinePreviews(previews);
    sheet.body.innerHTML = readyHtml({
      files: items.map((it) => it.name), destination, preview, unreadable: opts.unreadable ?? [],
    });
    const box = sheet.body.querySelector<HTMLInputElement>("#imp-replace-ok");
    const first = footState(preview, false);
    sheet.foot.innerHTML = sheetActions(
      { id: "sheet-add", label: U.addNewOnly },
      { id: "sheet-cancel", label: COPY.ui.common.cancel },
      first.showReplace ? { id: "sheet-replace", label: U.addReplace } : undefined);
    const add = sheet.foot.querySelector<HTMLButtonElement>("#sheet-add")!;
    const replace = sheet.foot.querySelector<HTMLButtonElement>("#sheet-replace");
    const paint = () => {
      const f = footState(preview, !!box?.checked);
      add.disabled = !f.canAdd;
      if (replace) replace.disabled = !f.canReplace;
    };
    paint();
    box?.addEventListener("change", paint);
    sheet.foot.querySelector("#sheet-cancel")!.addEventListener("click", sheet.close);
    add.addEventListener("click", () => { if (!add.disabled) void apply(previews, "add_new", preview.tooBig); });
    replace?.addEventListener("click", () => {
      if (!replace.disabled && box?.checked) void apply(previews, "replace", preview.tooBig);
    });
  };

  const apply = async (previews: ItemPreview[], mode: ImportMode, tooBig: number) => {
    const sum = (c: PackProgress["total"]) => c.nodes + c.edges + c.documents;
    sheet.foot.innerHTML = "";
    const at: { show: (p: PackProgress) => void; last?: PackProgress; toast?: ReturnType<typeof transferToast> } =
      { show: mountGauges(sheet.body, U.adding) };
    life.onClose = () => {
      const toast = transferToast();
      at.toast = toast;
      at.show = (p) => toast.say(U.destBackground(sum(p.done), sum(p.total)));
      if (at.last) at.show(at.last);
    };
    const stay = (e: BeforeUnloadEvent) => e.preventDefault();
    addEventListener("beforeunload", stay);
    let result: ApplyResult;
    try {
      result = await applyItems(previews, mode, owner, {
        onItem: (i, n, name) => {
          const label = sheet.body.querySelector<HTMLElement>(".sheet-progress > p");
          if (label && n > 1) label.textContent = U.addingFile(i + 1, n, name);
        },
        onStep: (p) => { at.last = p; at.show(p); },
      }, newImportId());
    } finally {
      removeEventListener("beforeunload", stay);
      life.onClose = () => {};
    }
    const made = landedTotals(result.landing);
    const failure = result.failure
      ? { partial: result.failure.partial || made.created + made.replaced > 0, message: result.failure.message }
      : null;
    const model = {
      landing: result.landing, importId: result.importId, mode, receipted: result.receipted,
      tooBig: Math.max(tooBig, result.tooBig), failure,
    };
    if (result.okItems > 0) {
      opts.onApplied?.(result);
      opts.onDone?.({ executed: true, landed: result.landing });
    }
    if (at.toast) {
      at.toast.finish([made.created > 0 ? U.receiptAdded(made.created) : U.receiptNone,
        made.replaced > 0 ? U.receiptReplaced(made.replaced) : "",
        failure ? (failure.message || (failure.partial ? U.importPartial : U.importFailed)) : ""]
        .filter(Boolean).join(" "));
      return;
    }
    sheet.body.innerHTML = receiptHtml(model);
    sheet.foot.innerHTML = sheetActions(
      { id: "sheet-go", label: U.viewMap },
      { id: "sheet-done", label: U.destClose });
    sheet.foot.querySelector("#sheet-done")!.addEventListener("click", sheet.close);
    sheet.foot.querySelector("#sheet-go")!.addEventListener("click", () => {
      sheet.close();
      location.hash = "#view";
      location.reload();
    });
    const tiesSlot = sheet.body.querySelector<HTMLElement>("#sheet-ties-slot");
    if (tiesSlot && result.okItems > 0)
      void mountTies(tiesSlot, { owner, ids: result.landing.created_ids,
                                 titles: titlesOfItems(previews.map((p) => p.item)) });
    if (opts.extractOffer !== false && result.docIds.length) void offerSheetExtract(sheet, owner, result.docIds);
  };

  const run = async () => {
    sheet.body.innerHTML = checkingHtml();
    closeOnly();
    try {
      const dest = await importDestination();
      if (cancelled()) return;
      if (!dest.writable) { quiet("readonly"); return; }
      const previews = await previewItems(items, owner, { cancelled });
      if (cancelled()) return;
      ready(previews, dest.label);
    } catch (e) {
      if (!cancelled()) quiet(classifyFailure(e));
    }
  };
  await run();
}

async function offerSheetExtract(sheet: Sheet, owner: string, docIds: string[]): Promise<void> {
  const slot = sheet.body.querySelector<HTMLElement>("#sheet-extract-slot");
  if (!slot) return;
  const n = await previewExtract(owner, docIds);
  if (!n || !slot.isConnected) return;
  const offer = document.createElement("p");
  offer.innerHTML = `<button class="btn" id="sheet-extract">${COPY.ui.viewx.edExtractOffer(n)}</button>`;
  slot.appendChild(offer);
  offer.querySelector("#sheet-extract")!.addEventListener("click", async () => {
    offer.innerHTML = `<span class="hint">${esc(COPY.packs.importing)}</span>`;
    const ap = await applyExtract(owner, docIds);
    if (!offer.isConnected) return;
    offer.innerHTML = `<span class="hint">${
      ap.refused ? esc(COPY.author.exRefusedDocs(ap.refused))
        : COPY.ui.viewx.edExtractDone(ap.created, ap.mentions)}</span>`;
    if (!ap.createdIds.length) return;
    const ties = document.createElement("div");
    slot.appendChild(ties);
    void mountTies(ties, { owner, ids: ap.createdIds, titles: ap.titles });
  });
}

export async function openImportFiles(files: File[], opts: ImportOpts = {}): Promise<void> {
  const { items, unreadable } = await readImportItems(files);
  if (!items.length) {
    const sheet = openSheet({ title: COPY.ui.sheet.importTitle });
    sheet.body.innerHTML = `<div class="error-banner">${COPY.packs.error}</div>`;
    sheet.foot.innerHTML = sheetActions({ id: "sheet-close", label: COPY.ui.common.cancel });
    sheet.foot.querySelector("#sheet-close")!.addEventListener("click", sheet.close);
    return;
  }
  await openImportPreview(items, { ...opts, unreadable });
}

export function openImportSheet(pack: any, onDone?: (res: any) => void, name = ".vincpack"): void {
  void openImportPreview([{ kind: "pack", name, pack }], { onDone });
}

export function pickAndImport(onDone?: (res: any) => void) {
  const input = document.createElement("input");
  input.type = "file";
  input.multiple = true;
  input.accept = ".vincpack,.json,.md,.markdown,.txt,.rst,.pdf," +
                 "application/json,application/zip,text/markdown,text/plain,application/pdf";
  input.style.display = "none";
  document.body.appendChild(input);
  input.addEventListener("change", () => {
    const files = Array.from(input.files ?? []);
    input.remove();
    if (files.length) void openImportFiles(files, { onDone });
  });
  input.click();
}
