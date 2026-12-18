import { api, canWriteHere, cfg, remote, teamsApi, type PackProgress } from "./api";
import { COPY } from "./copy";
import { docImportError, docPreviewEntry, importDocFile, isDocFile } from "./doc-import";
import { readPackFile } from "./packfile";
import {
  addDocMove, addLanding, addPreview, chunkOperationId, emptyLanding, emptyPreview, mergeLanding,
  newImportId, replaceIdsFrom, type ImportMode, type ImportPreview, type Landing,
} from "./import-plan";

export type ImportItem =
  | { kind: "pack"; name: string; pack: any }
  | { kind: "fragment"; name: string; fragment: Record<string, unknown> }
  | { kind: "doc"; name: string; file: File };

export type DocState = "new" | "changed" | "skipped";
export type ItemPreview = { item: ImportItem; preview: ImportPreview; docState?: DocState; docId?: string };

export async function readImportItems(files: File[]): Promise<{ items: ImportItem[]; unreadable: string[] }> {
  const items: ImportItem[] = [];
  const unreadable: string[] = [];
  for (const f of files) {
    if (isDocFile(f)) { items.push({ kind: "doc", name: f.name, file: f }); continue; }
    try {
      const obj: any = await readPackFile(f);
      if (obj && obj.vinc_pack !== undefined) items.push({ kind: "pack", name: f.name, pack: obj });
      else if (obj && obj.fragment && (obj.fragment.nodes || obj.fragment.edges))
        items.push({ kind: "fragment", name: f.name, fragment: obj.fragment });
      else if (obj && (obj.nodes || obj.edges)) items.push({ kind: "fragment", name: f.name, fragment: obj });
      else unreadable.push(f.name);
    } catch { unreadable.push(f.name); }
  }
  return { items, unreadable };
}

export async function importDestination(): Promise<{ writable: boolean; label: string }> {
  const ui = COPY.ui.intakeUi;
  const writable = await canWriteHere().catch(() => true);
  if (!remote()) return { writable, label: ui.destinationLocal };
  if (!cfg.team) return { writable, label: ui.destinationPersonal };
  const team = cfg.team;
  const teams = await teamsApi.list().catch(() => []);
  const name = teams.find((t) => t.id === team)?.name;
  return { writable, label: ui.destinationTeam(name || ui.selectedTeam) };
}

const docStateOf = (p: ImportPreview): DocState =>
  p.counts.new.documents > 0 ? "new" : p.counts.changed.documents > 0 ? "changed" : "skipped";

async function previewOne(item: ImportItem, owner: string, hooks: PreviewHooks, solo: boolean): Promise<ItemPreview> {
  if (item.kind === "pack")
    return { item, preview: await api.importPreview({ pack: item.pack }, owner, undefined,
                                                       solo ? hooks.onStep : undefined, hooks.cancelled) };
  if (item.kind === "fragment")
    return { item, preview: await api.importPreview({ fragment: item.fragment }, owner) };
  const entry = await docPreviewEntry(item.file);
  const preview = await api.importPreview({ docs: [entry] }, owner);
  const state = docStateOf(preview);
  const row = state === "changed" ? preview.changed[0] : state === "skipped" ? preview.skipped[0] : undefined;
  return { item, preview, docState: state, ...(row?.id ? { docId: row.id } : {}) };
}

export type PreviewHooks = { onStep?: (p: PackProgress) => void; cancelled?: () => boolean };

export async function previewItems(items: ImportItem[], owner: string, hooks: PreviewHooks = {}): Promise<ItemPreview[]> {
  const out: ItemPreview[] = new Array(items.length);
  let next = 0;
  const worker = async () => {
    for (;;) {
      const i = next++;
      if (i >= items.length || hooks.cancelled?.()) return;
      out[i] = await previewOne(items[i]!, owner, hooks, items.length === 1);
    }
  };
  await Promise.all(Array.from({ length: Math.min(4, items.length) }, worker));
  return out;
}

export function combinePreviews(list: ItemPreview[]): ImportPreview {
  const total = emptyPreview();
  for (const p of list) {
    if (!p) continue;
    addPreview(total, p.preview);
    total.tooBig += p.preview.tooBig;
  }
  return total;
}

export type DocChanges = { added: number; refreshed: number; unchanged: number; saved: number };
export type ApplyHooks = {
  onItem?: (index: number, count: number, name: string) => void;
  onStep?: (p: PackProgress) => void;
};
export type ApplyResult = {
  importId: string; mode: ImportMode; landing: Landing; receipted: boolean;
  okItems: number; docItems: number; docIds: string[]; docChanges: DocChanges;
  nodes: number; edges: number; conflicts: number; tooBig: number;
  failure: { name: string; partial: boolean; message: string | null } | null;
  failed: string[];
};

async function applyFragment(item: Extract<ImportItem, { kind: "fragment" }>, mode: ImportMode, owner: string,
                             ids: string[] | undefined, importId: string, key: string, receipts: boolean): Promise<any> {
  const base: Record<string, unknown> = {
    ...item.fragment, owner, import_mode: mode,
    ...(mode === "replace" && ids ? { replace_ids: ids } : {}),
  };
  const operationId = receipts ? await chunkOperationId(importId, key) : undefined;
  const res: any = await api.ingestFragment(operationId ? { ...base, operation_id: operationId } : base);
  if (operationId && res?.executed === false && res.error === "receipt_atomicity_not_supported")
    return { ...(await api.ingestFragment(base)), receiptsOff: true };
  return res;
}

export async function applyItems(list: ItemPreview[], mode: ImportMode, owner: string,
                                 hooks: ApplyHooks = {}, importId = newImportId()): Promise<ApplyResult> {
  const landing = emptyLanding();
  const docIds: string[] = [];
  const docChanges: DocChanges = { added: 0, refreshed: 0, unchanged: 0, saved: 0 };
  const result: ApplyResult = {
    importId, mode, landing, receipted: true, okItems: 0, docItems: 0, docIds, docChanges,
    nodes: 0, edges: 0, conflicts: 0, tooBig: 0, failure: null, failed: [],
  };
  let receipts = true;
  for (const [i, entry] of list.entries()) {
    const { item } = entry;
    hooks.onItem?.(i, list.length, item.name);
    const ids = mode === "replace" ? replaceIdsFrom(entry.preview) : undefined;
    try {
      if (item.kind === "pack") {
        const res: any = await api.importPack(item.pack, owner, undefined, hooks.onStep,
          { mode, ...(ids ? { replaceIds: ids } : {}), ...(receipts ? { operationId: importId } : {}), itemKey: `p${i}` });
        if (res.executed === false) throw Object.assign(new Error(String(res.error || "import failed")), { sent: res.sent });
        if (res.receipted === false) receipts = false;
        mergeLanding(landing, res.landed);
        result.conflicts += (res.id_conflicts || []).length;
        result.tooBig += Number(res.too_big) || 0;
      } else if (item.kind === "fragment") {
        const res: any = await applyFragment(item, mode, owner, ids, importId, `f${i}`, receipts);
        if (res?.executed === false) throw new Error(String(res.error || "import failed"));
        if (res?.receiptsOff) receipts = false;
        addLanding(landing, res);
        result.conflicts += (res?.id_conflicts || []).length;
      } else {
        const state = entry.docState ?? "skipped";
        if (state === "new" || (state === "changed" && mode === "replace")) {
          const index = new Map<string, string>();
          if (state === "changed" && entry.docId) index.set(item.file.name, entry.docId);
          const r = await importDocFile(item.file, owner, index, state === "new" ? { createOnly: true } : {});
          if (r.skipped && r.outcome === "unchanged") { addDocMove(landing, "skipped"); docChanges.unchanged++; }
          else if (state === "new") { addDocMove(landing, "created"); docChanges.added++; if (r.docId) docIds.push(r.docId); }
          else { addDocMove(landing, "replaced"); docChanges.refreshed++; if (r.docId) docIds.push(r.docId); }
        } else {
          addDocMove(landing, "skipped");
          docChanges.unchanged++;
        }
      }
      if (item.kind === "doc") result.docItems++;
      result.okItems++;
    } catch (e: any) {
      const message = item.kind === "doc" ? docImportError(e, item.name) : null;
      result.failure = { name: item.name, partial: Number(e?.sent) > 0, message };
      result.failed = list.slice(i).map((x) => x.item.name);
      break;
    }
  }
  result.receipted = receipts;
  result.nodes = landing.nodes.created + landing.nodes.replaced;
  result.edges = landing.edges.created;
  return result;
}
