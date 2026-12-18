export type BrowserFileLike = {
  name: string;
  webkitRelativePath?: string;
  size?: number;
  arrayBuffer(): Promise<ArrayBuffer>;
  text?(): Promise<string>;
};

export type VaultNoteJSON = {
  rel: string;
  title: string;
  origin: string;
  content_hash: string;
  topic: string | null;
  tags: string[];
  props: Record<string, string>;
  aliases: string[];
  dataview: number;
  text: string;
};

export type VaultPairJSON = {
  src: string;
  dst: string;
  wheres: string[];
};

export type VaultJSON = {
  namespace: string;
  notes: VaultNoteJSON[];
  skipped: Array<{ path: string; reason: string }>;
  attachments: string[];
  pairs: VaultPairJSON[];
  dangling: Array<{ target: string; from: string[] }>;
  embeds: Array<{ from: string; target: string; found: boolean }>;
  occurrences: number;
};

export const ORIGIN_PREFIX = "markdown:";
export const MIRROR_WARNING =
  "each run replaces the tags and properties of the imported notes' mirrors with "
  + "the values in the notes; edits made to them in Vinc are lost";

const LINK_RE = /(!?)\[\[([^\[\]|#^]*)((?:#|\^)[^\[\]|]*)?(?:\|([^\[\]]*))?\]\]/g;
const TAG_RE = /(?<![\p{L}\p{N}_/#&])#([\p{L}\p{N}_\-/]+)/gu;
const FENCE_RE = /^(```|~~~)[\s\S]*?^\1[^\n]*$/gm;
const DATAVIEW_RE = /^(```|~~~)\s*dataview(js)?\b/gm;
const INLINE_CODE_RE = /`[^`\n]*`/g;
const INLINE_FIELD_RE = /^\s*[-*]?\s*([A-Za-z_][\w\-]*)::/;
const FM_KEY_RE = /^([^\s:#\-][^:]*?)\s*:(?:\s+(.*)|)$/;
const TAG_KEYS = ["tags", "tag"];
const ALIAS_KEYS = ["aliases", "alias"];
const SUPERSEDES = "supersedes";

function lexCmp(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

function casefold(text: string): string {
  return text.toLowerCase().replace(/ß/g, "ss");
}

export function normalizeDomain(domain: string | null | undefined): string {
  if (!domain) return "";
  return String(domain).split("/").map((p) => p.trim()).filter(Boolean).join("/");
}

function unquote(raw: string): string {
  let value = raw.trim();
  if (value.length >= 2 && value[0] === value[value.length - 1] && (value[0] === '"' || value[0] === "'")) {
    return value.slice(1, -1);
  }
  const hashIdx = value.indexOf(" #");
  if (hashIdx >= 0) value = value.slice(0, hashIdx).trimEnd();
  return value;
}

function splitFlow(inner: string): string[] {
  const items: string[] = [];
  let depth = 0;
  let quote = "";
  let cur = "";
  for (const ch of inner) {
    if (quote) {
      cur += ch;
      if (ch === quote) quote = "";
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (ch === "[") {
      depth++;
    } else if (ch === "]") {
      depth--;
    } else if (ch === "," && depth === 0) {
      items.push(cur);
      cur = "";
      continue;
    }
    cur += ch;
  }
  items.push(cur);
  return items.filter((item) => item.trim()).map(unquote);
}

function parseFmValue(raw: string): unknown {
  const value = raw.trim();
  if (value.startsWith("[") && value.endsWith("]") && !value.startsWith("[[")) {
    return splitFlow(value.slice(1, -1));
  }
  if (value.startsWith("{") && value.endsWith("}")) {
    return {};
  }
  return unquote(value);
}

function splitLinesKeepEnds(text: string): string[] {
  const out: string[] = [];
  let start = 0;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === "\r") {
      if (text[i + 1] === "\n") {
        out.push(text.slice(start, i + 2));
        i++;
      } else {
        out.push(text.slice(start, i + 1));
      }
      start = i + 1;
    } else if (text[i] === "\n") {
      out.push(text.slice(start, i + 1));
      start = i + 1;
    }
  }
  if (start < text.length) out.push(text.slice(start));
  return out;
}

function splitLines(text: string): string[] {
  if (!text) return [];
  const lines = text.split(/\r\n|\n|\r/);
  if (lines.length && lines[lines.length - 1] === "" && /(\r\n|\n|\r)$/.test(text)) {
    lines.pop();
  }
  return lines;
}

function parseFrontMatter(block: string): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  const lines = splitLines(block);
  let i = 0;
  while (i < lines.length) {
    const line = lines[i]!;
    const m = FM_KEY_RE.exec(line);
    i++;
    if (!m) continue;
    const key = m[1]!.trim();
    const raw = (m[2] || "").trim();
    if (raw === "|" || raw === "|-" || raw === ">" || raw === ">-" || raw === "|+" || raw === ">+") {
      const chunk: string[] = [];
      while (i < lines.length && (!lines[i]!.trim() || lines[i]![0] === " " || lines[i]![0] === "\t")) {
        chunk.push(lines[i]!.trim());
        i++;
      }
      out[key] = chunk.join(raw.startsWith("|") ? "\n" : " ").trim();
      continue;
    }
    if (raw) {
      out[key] = parseFmValue(raw);
      continue;
    }
    const items: string[] = [];
    let nested = false;
    while (i < lines.length && (!lines[i]!.trim() || lines[i]![0] === " " || lines[i]![0] === "\t" || lines[i]![0] === "-")) {
      const stripped = lines[i]!.trim();
      i++;
      if (!stripped) continue;
      if (stripped.startsWith("- ") || stripped === "-") {
        items.push(unquote(stripped.slice(1)));
      } else {
        nested = true;
      }
    }
    out[key] = nested && !items.length ? {} : items.length ? items : "";
  }
  return out;
}

function splitNote(text: string): [Record<string, unknown>, string] {
  if (!(text.startsWith("---\n") || text.startsWith("---\r\n"))) return [{}, text];
  const lines = splitLinesKeepEnds(text);
  for (let idx = 1; idx < lines.length; idx++) {
    const stripped = lines[idx]!.replace(/[\r\n]+$/, "");
    if (stripped === "---" || stripped === "...") {
      return [parseFrontMatter(lines.slice(1, idx).join("")), lines.slice(idx + 1).join("")];
    }
  }
  return [{}, text];
}

function asStrings(value: unknown): string[] {
  if (typeof value === "string") return [value];
  if (Array.isArray(value)) return value.filter((x): x is string => typeof x === "string");
  return [];
}

function tagList(value: unknown): string[] {
  const out: string[] = [];
  for (const item of asStrings(value)) {
    for (const part of item.split(/[,\s]+/)) {
      const cleaned = part.trim().replace(/^#+/, "");
      if (cleaned) out.push(cleaned);
    }
  }
  return out;
}

function codeFree(body: string): string {
  return body.replace(FENCE_RE, "").replace(INLINE_CODE_RE, "");
}

function bodyTags(plain: string): string[] {
  const out: string[] = [];
  for (const m of plain.matchAll(TAG_RE)) {
    const t = m[1]!;
    if (/^\d+$/.test(t.replace(/\//g, ""))) continue;
    if (/^\d+$/.test(t.replace(/[\/\-_]/g, ""))) continue;
    out.push(t);
  }
  return out;
}

function uniqueStrings(items: string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const it of items) {
    if (!seen.has(it)) {
      seen.add(it);
      out.push(it);
    }
  }
  return out;
}

function firstKey(front: Record<string, unknown>, keys: string[]): unknown {
  for (const k of keys) {
    if (Object.prototype.hasOwnProperty.call(front, k)) return front[k];
  }
  return null;
}

function parentDir(rel: string): string {
  const slash = rel.lastIndexOf("/");
  return slash < 0 ? "" : rel.slice(0, slash);
}

function stemOf(rel: string): string {
  const base = rel.includes("/") ? rel.slice(rel.lastIndexOf("/") + 1) : rel;
  const dot = base.lastIndexOf(".");
  return dot > 0 ? base.slice(0, dot) : base;
}

async function sha256Hex(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

type InternalNote = VaultNoteJSON & {
  links: Array<[string, string, boolean]>;
};

class NoteResolver {
  byStem = new Map<string, InternalNote[]>();
  byAlias = new Map<string, InternalNote[]>();
  byPath = new Map<string, InternalNote>();

  constructor(notes: InternalNote[]) {
    for (const note of notes) {
      const sk = casefold(note.title);
      const sArr = this.byStem.get(sk) || [];
      sArr.push(note);
      this.byStem.set(sk, sArr);
      this.byPath.set(casefold(note.rel.slice(0, -3)), note);
      for (const alias of note.aliases) {
        const ak = casefold(alias);
        const aArr = this.byAlias.get(ak) || [];
        aArr.push(note);
        this.byAlias.set(ak, aArr);
      }
    }
  }

  resolve(target: string, source: InternalNote): InternalNote | null {
    let key = target.trim();
    if (key.toLowerCase().endsWith(".md")) key = key.slice(0, -3);
    key = casefold(key);
    if (!key) return null;
    if (key.includes("/")) {
      const hit = this.byPath.get(key.replace(/^\/+/, ""));
      if (hit) return hit;
      const ends: InternalNote[] = [];
      for (const [p, n] of this.byPath.entries()) {
        if (p.endsWith("/" + key)) ends.push(n);
      }
      if (ends.length) {
        ends.sort((a, b) => (a.rel.length - b.rel.length) || lexCmp(a.rel, b.rel));
        return ends[0]!;
      }
      key = key.slice(key.lastIndexOf("/") + 1);
    }
    const cands = this.byStem.get(key) || this.byAlias.get(key) || [];
    if (!cands.length) return null;
    const folder = parentDir(source.rel);
    const sorted = [...cands].sort((a, b) => {
      const da = parentDir(a.rel) !== folder ? 1 : 0;
      const db = parentDir(b.rel) !== folder ? 1 : 0;
      if (da !== db) return da - db;
      if (a.rel.length !== b.rel.length) return a.rel.length - b.rel.length;
      return lexCmp(a.rel, b.rel);
    });
    return sorted[0]!;
  }
}

function normalizeEntries(files: BrowserFileLike[]): { rootName: string; entries: Array<{ file: BrowserFileLike; rel: string }> } {
  const rawPaths = files.map((f) => (f.webkitRelativePath || f.name).replace(/\\/g, "/").replace(/^\/+/, ""));
  const firstSegments = new Set(rawPaths.map((p) => (p.includes("/") ? p.split("/")[0]! : "")));
  const hasSharedRoot = firstSegments.size === 1 && Boolean([...firstSegments][0]);
  const rootName = hasSharedRoot ? [...firstSegments][0]! : "folder";
  const entries: Array<{ file: BrowserFileLike; rel: string }> = [];
  for (let i = 0; i < files.length; i++) {
    const full = rawPaths[i]!;
    const rel = hasSharedRoot && full.startsWith(rootName + "/") ? full.slice(rootName.length + 1) : full;
    if (!rel) continue;
    const parts = rel.split("/").filter(Boolean);
    if (parts.some((p) => p.startsWith("."))) continue;
    entries.push({ file: files[i]!, rel: parts.join("/") });
  }
  entries.sort((a, b) => lexCmp(a.rel, b.rel));
  return { rootName, entries };
}

export async function parseMarkdownFiles(files: BrowserFileLike[], namespaceOverride?: string): Promise<VaultJSON> {
  const { rootName, entries } = normalizeEntries(files);
  const namespace = String(namespaceOverride || rootName);
  const notes: InternalNote[] = [];
  const skipped: Array<{ path: string; reason: string }> = [];
  const attachments = new Set<string>();
  const decoder = new TextDecoder("utf-8", { fatal: true });

  for (const { file, rel } of entries) {
    if (!rel.toLowerCase().endsWith(".md")) {
      attachments.add(rel);
      continue;
    }
    let text: string;
    try {
      const buf = await file.arrayBuffer();
      text = decoder.decode(buf).replace(/^\uFEFF/, "");
    } catch {
      skipped.push({ path: rel, reason: "not UTF-8 text" });
      continue;
    }
    if (!text.trim()) {
      skipped.push({ path: rel, reason: "empty note" });
      continue;
    }
    const [front, body] = splitNote(text);
    const plain = codeFree(body);
    const folder = parentDir(rel);
    const domain = front.domain;
    const topicNorm = typeof domain === "string" && domain.trim()
      ? normalizeDomain(domain)
      : folder ? normalizeDomain(folder) : "";
    const tags = uniqueStrings([...tagList(firstKey(front, TAG_KEYS)), ...bodyTags(plain)]);
    const aliases = asStrings(firstKey(front, ALIAS_KEYS)).map((a) => a.trim()).filter(Boolean);
    const props: Record<string, string> = {};
    for (const [k, v] of Object.entries(front)) {
      if (typeof v === "string" && !TAG_KEYS.includes(k) && !ALIAS_KEYS.includes(k)) {
        props[k] = v;
      }
    }
    const dataview = [...body.matchAll(DATAVIEW_RE)].length;
    const links: Array<[string, string, boolean]> = [];
    for (const [k, v] of Object.entries(front)) {
      if (TAG_KEYS.includes(k) || ALIAS_KEYS.includes(k)) continue;
      for (const item of asStrings(v)) {
        for (const m of item.matchAll(LINK_RE)) {
          links.push([m[2] || "", k, Boolean(m[1])]);
        }
      }
    }
    for (const line of splitLines(plain)) {
      const im = INLINE_FIELD_RE.exec(line);
      const where = im ? im[1]! : "body";
      for (const m of line.matchAll(LINK_RE)) {
        links.push([m[2] || "", where, Boolean(m[1])]);
      }
    }
    notes.push({
      rel,
      title: stemOf(rel),
      origin: ORIGIN_PREFIX + rel,
      content_hash: await sha256Hex(text),
      topic: topicNorm || null,
      tags,
      props,
      aliases,
      dataview,
      text,
      links,
    });
  }

  notes.sort((a, b) => lexCmp(a.rel, b.rel));
  skipped.sort((a, b) => lexCmp(a.path, b.path));

  const resolver = new NoteResolver(notes);
  const pairMap = new Map<string, { src: string; dst: string; wheres: Set<string> }>();
  const danglingMap = new Map<string, string[]>();
  const embeds: Array<{ from: string; target: string; found: boolean }> = [];
  let occurrences = 0;

  const hasAttachment = (target: string): boolean => {
    const key = casefold(target.trim());
    for (const a of attachments) {
      const low = casefold(a);
      if (low === key || low.endsWith("/" + key)) return true;
    }
    return false;
  };

  for (const note of notes) {
    for (const [target, where, embed] of note.links) {
      if (embed) {
        const hit = resolver.resolve(target, note);
        embeds.push({ from: note.rel, target: target.trim(), found: Boolean(hit) || hasAttachment(target) });
        continue;
      }
      if (!target.trim()) continue;
      occurrences++;
      const hit = resolver.resolve(target, note);
      if (!hit) {
        const t = target.trim();
        const arr = danglingMap.get(t) || [];
        if (!arr.includes(note.rel)) arr.push(note.rel);
        danglingMap.set(t, arr);
        continue;
      }
      if (hit === note) continue;
      const pk = `${note.rel}\u0000${hit.rel}`;
      let entry = pairMap.get(pk);
      if (!entry) {
        entry = { src: note.rel, dst: hit.rel, wheres: new Set() };
        pairMap.set(pk, entry);
      }
      entry.wheres.add(where);
    }
  }

  const pairs = [...pairMap.values()]
    .sort((a, b) => lexCmp(a.src, b.src) || lexCmp(a.dst, b.dst))
    .map((p) => ({ src: p.src, dst: p.dst, wheres: [...p.wheres].sort(lexCmp) }));
  const dangling = [...danglingMap.entries()]
    .sort((a, b) => lexCmp(a[0], b[0]))
    .map(([target, from]) => ({ target, from }));

  return {
    namespace,
    notes: notes.map(({ links: _links, ...rest }) => rest),
    skipped,
    attachments: [...attachments].sort(lexCmp),
    pairs,
    dangling,
    embeds,
    occurrences,
  };
}

function mirrorId(docId: string): string {
  return "concept:doc." + docId;
}

export function planMarkdownEdges(
  vault: VaultJSON,
  docIds: Record<string, string>,
): { edges: Array<Record<string, unknown>>; pending: number } {
  const edges: Array<Record<string, unknown>> = [];
  let pending = 0;
  const related = new Map<string, { src: string; dst: string; wheres: Set<string> }>();
  const rkey = (a: string, b: string) => `${a}\u0000${b}`;

  for (const pair of vault.pairs) {
    const srcId = docIds[pair.src];
    const dstId = docIds[pair.dst];
    if (!srcId || !dstId) {
      pending++;
      continue;
    }
    const wheres = new Set(pair.wheres);
    if (wheres.has(SUPERSEDES)) {
      edges.push({ from: mirrorId(srcId), to: mirrorId(dstId), type: "supersedes", evidence: SUPERSEDES });
    }
    wheres.delete(SUPERSEDES);
    if (wheres.size) {
      const fwd = rkey(pair.src, pair.dst);
      const rev = rkey(pair.dst, pair.src);
      const existing = related.get(rev) || related.get(fwd);
      if (existing) {
        for (const w of wheres) existing.wheres.add(w);
      } else {
        related.set(fwd, { src: pair.src, dst: pair.dst, wheres });
      }
    }
  }
  for (const item of related.values()) {
    edges.push({
      from: mirrorId(docIds[item.src]!),
      to: mirrorId(docIds[item.dst]!),
      type: "relates_to",
      evidence: [...item.wheres].sort(lexCmp).join(", "),
    });
  }
  return { edges, pending };
}

export function buildMirrorNodes(
  vault: VaultJSON,
  docIds: Record<string, string>,
): Array<Record<string, unknown>> {
  return vault.notes
    .filter((n) => Boolean(docIds[n.rel]))
    .map((n) => ({
      id: mirrorId(docIds[n.rel]!),
      type: "concept",
      tags: n.tags,
      props: n.props,
    }));
}
