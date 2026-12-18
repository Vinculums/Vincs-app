import { COPY } from "./copy";
import { api, logError, remote } from "./api";
import { bodyTitle } from "./doc-title";
import { sha256Hex } from "./import-plan";

const TEXT_EXT = /\.(md|markdown|txt|text|rst)$/i;
const BIN_EXT = /\.pdf$/i;
const DOC_EXT = /\.(md|markdown|txt|text|rst|pdf)$/i;

export const isDocFile = (f: File): boolean => DOC_EXT.test(f.name);

const WEB_BODY_LIMIT = 3_800_000;
const WEB_BINARY_LIMIT = Math.floor((WEB_BODY_LIMIT * 3) / 4);

type DocImport = {
  docId: string;
  title: string;
  skipped: boolean;
  outcome: "added" | "refreshed" | "unchanged" | "saved";
};

type Coded = Error & { code?: string };

function coded(code: string, message: string): Coded {
  const e = new Error(message) as Coded;
  e.code = code;
  return e;
}

function tooLarge(name: string, limitBytes: number): Coded {
  const mb = (limitBytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, "");
  return coded("doc_too_large", COPY.ui.intakeUi.tooLarge(name, mb));
}

function serverFailure(res: { error?: string }, name: string): Coded {
  const code = res.error || "";
  const table: Partial<Record<string, (n: string) => string>> =
    COPY.ui.intakeUi.docError;
  const make = table[code];
  return make ? coded("doc_rejected", make(name)) : new Error(code || "doc put failed");
}

export function docImportError(e: unknown, _name: string): string | null {
  const err = e as Coded | null;
  return err && (err.code === "doc_too_large" || err.code === "doc_rejected")
    ? err.message : null;
}

export async function originIndex(owner: string): Promise<Map<string, string>> {
  const idx = new Map<string, string>();
  try {
    const res = await api.docList(owner);
    for (const d of res.docs || []) if (d.origin) idx.set(d.origin, d.doc_id);
  } catch (e) { logError("doc-import.list", e); }
  return idx;
}

function toBase64(bytes: Uint8Array): string {
  let bin = "";
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    bin += String.fromCharCode(...bytes.subarray(i, i + step));
  }
  return btoa(bin);
}

function guardJsonSize(body: unknown, name: string): void {
  if (!remote()) return;
  const n = new TextEncoder().encode(JSON.stringify(body)).length;
  if (n > WEB_BODY_LIMIT) throw tooLarge(name, WEB_BODY_LIMIT);
}

async function readDocText(f: File): Promise<string | null> {
  if (BIN_EXT.test(f.name) || !TEXT_EXT.test(f.name)) return null;
  const text = await f.text();
  return text.includes("\uFFFD") ? null : text;
}

export type DocPreviewEntry = { origin: string; title: string; content_hash?: string };

export async function docPreviewEntry(f: File): Promise<DocPreviewEntry> {
  const fallback = f.name.replace(DOC_EXT, "");
  const text = await readDocText(f);
  if (text === null) return { origin: f.name, title: fallback };
  const hash = await sha256Hex(text);
  return { origin: f.name, title: bodyTitle(text) || fallback, ...(hash ? { content_hash: hash } : {}) };
}

export async function importDocFile(
  f: File, owner: string, index?: Map<string, string>, opts: { createOnly?: boolean } = {},
): Promise<DocImport> {
  let title = f.name.replace(DOC_EXT, "");
  const origin = f.name;
  const createOnly = opts.createOnly === true;
  const id = createOnly ? undefined : index?.get(origin);
  const binary = BIN_EXT.test(f.name) || !TEXT_EXT.test(f.name);

  if (remote() && f.size > (binary ? WEB_BINARY_LIMIT : WEB_BODY_LIMIT)) {
    throw tooLarge(f.name, binary ? WEB_BINARY_LIMIT : WEB_BODY_LIMIT);
  }

  let res: { executed: boolean; doc_id?: string; skipped?: boolean; created?: boolean; error?: string };
  const text = await readDocText(f);

  if (text !== null) {
    title = bodyTitle(text) || title;
    const body = { owner, text, id, title, origin };
    guardJsonSize(body, f.name);
    res = await api.docPut(owner, text, id, title, undefined, origin, undefined, undefined, createOnly);
  } else {
    const b64 = toBase64(new Uint8Array(await f.arrayBuffer()));
    guardJsonSize({ owner, filename: f.name, data_b64: b64, id, title }, f.name);
    res = await api.docPutFile(owner, f.name, b64, id, title, createOnly);
  }

  if (createOnly && !res.executed && res.error === "write_conflict")
    return { docId: "", title, skipped: true, outcome: "unchanged" };
  if (!res.executed) throw serverFailure(res, f.name);
  const docId = res.doc_id || id || "";
  if (docId) index?.set(origin, docId);
  const outcome = res.skipped === true ? "unchanged"
    : res.created === true ? "added" : res.created === false ? "refreshed" : "saved";
  return { docId, title, skipped: res.skipped === true, outcome };
}

export async function previewExtract(owner: string, docIds: string[]): Promise<number> {
  let n = 0;
  for (const id of docIds) {
    if (!id) continue;
    try {
      const res = await api.docExtract(owner, id, false);
      if (res.executed) n += (res.candidates || []).length;
    } catch (e) { logError("doc-import.extract", e); }
  }
  return n;
}

export function createdByExtract(res: {
  applied?: { created_ids?: string[] }; candidates?: ReadonlyArray<{ title?: string; slug?: string }>;
} | null | undefined): { ids: string[]; titles: Record<string, string> } {
  const raw = res?.applied?.created_ids;
  const ids = Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string") : [];
  const titles: Record<string, string> = {};
  for (const c of res?.candidates ?? []) {
    if (c?.slug && c.title) titles[`concept:${c.slug}`] = c.title;
  }
  return { ids, titles };
}

export async function applyExtract(
  owner: string, docIds: string[],
): Promise<{ created: number; mentions: number; refused: number; createdIds: string[]; titles: Record<string, string> }> {
  let created = 0, mentions = 0, refused = 0;
  const createdIds: string[] = [];
  const titles: Record<string, string> = {};
  for (const id of docIds) {
    if (!id) continue;
    try {
      const res = await api.docExtract(owner, id, true);
      if (!res.executed) { refused++; continue; }
      created += res.applied?.created || 0;
      mentions += res.mentions || 0;
      const found = createdByExtract(res);
      createdIds.push(...found.ids);
      Object.assign(titles, found.titles);
    } catch { refused++; }
  }
  return { created, mentions, refused, createdIds, titles };
}
