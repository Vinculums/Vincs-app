export type BrowserFile = {
  name: string;
  webkitRelativePath?: string;
  size?: number;
  arrayBuffer(): Promise<ArrayBuffer>;
  text?(): Promise<string>;
};

export type SourceNodeJSON = {
  source_id: string;
  source_type: string;
  title: string;
  props: Record<string, unknown>;
  labels: string[];
  tags: string[];
  topic: string | null;
  date: string | null;
  origin: string;
};

export type SourceEdgeJSON = {
  src: string;
  dst: string;
  rel_type: string;
  props: Record<string, unknown>;
  src_type: string;
  dst_type: string;
  origin: string;
};

export type SourceGraphJSON = {
  fmt: string;
  namespace: string;
  nodes: SourceNodeJSON[];
  edges: SourceEdgeJSON[];
  duplicates: Array<Record<string, unknown>>;
  back_columns: Array<Record<string, unknown>>;
  dangling_edges: Array<Record<string, unknown>>;
  skipped_files: Array<{ path: string; reason: string }>;
  type_columns: Record<string, string[]>;
};

const DEFAULT_MAPPING_FILE = "vinc-mapping.json";
const NOTION_URL_RE = /\(https?:\/\/(?:www\.)?notion\.so\/[^\s)]+\)/g;
const NOTION_URL_TEST_RE = /\(https?:\/\/(?:www\.)?notion\.so\/[^\s)]+\)/;
const NOTION_STEM_HEX_RE = /(?:\s+|_|-)[0-9a-f]{32}(?:_all)?$/i;
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?$/;
const ISO_PARTIAL_RE = /^\d{4}(?:-\d{2})?$/;
const SLASH_DATE_RE = /^(\d{4})\/(\d{1,2})\/(\d{1,2})$/;
const MONTH_DATE_RE = /^([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})(?:\s+(\d{1,2}):(\d{2})(?:\s+(AM|PM))?)?$/i;
const CURRENCY_RE = /^\$([\d,]+)(?:\.(\d+))?$/;
const PERCENT_RE = /^(-?\d+(?:\.\d+)?)%$/;
const INT_RE = /^-?(?:0|[1-9]\d*)$/;
const FLOAT_RE = /^-?(?:0|[1-9]\d*)\.\d+$/;
const TYPED_COL_RE = /^([^:]*):(ID|LABEL|START_ID|END_ID|TYPE|IGNORE|int|long|short|byte|float|double|boolean|bool|string|date|datetime|string\[\]|int\[\]|long\[\]|float\[\]|double\[\]|boolean\[\])(?:\([^)]*\))?$/i;

const MONTHS: Record<string, number> = {
  january: 1, jan: 1,
  february: 2, feb: 2,
  march: 3, mar: 3,
  april: 4, apr: 4,
  may: 5,
  june: 6, jun: 6,
  july: 7, jul: 7,
  august: 8, aug: 8,
  september: 9, sep: 9,
  october: 10, oct: 10,
  november: 11, nov: 11,
  december: 12, dec: 12,
};

function lexCmp(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

function casefold(text: string): string {
  return text.toLowerCase().replace(/ß/g, "ss");
}

export function slugify(text: string, fallback = "graph"): string {
  const cleaned = String(text || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return cleaned || fallback;
}

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function validIsoDate(y: number, mo: number, d: number): string | null {
  if (mo < 1 || mo > 12 || d < 1 || d > 31) return null;
  const dt = new Date(Date.UTC(y, mo - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) return null;
  return `${String(y).padStart(4, "0")}-${String(mo).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

export function parseDate(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const s = value.trim();
  if (!s) return null;
  if (ISO_DATE_RE.test(s)) return s.slice(0, 10);
  if (ISO_PARTIAL_RE.test(s)) return s;
  const sm = SLASH_DATE_RE.exec(s);
  if (sm) {
    return validIsoDate(Number(sm[1]), Number(sm[2]), Number(sm[3]));
  }
  const mm = MONTH_DATE_RE.exec(s);
  if (mm) {
    const mo = MONTHS[mm[1]!.toLowerCase()];
    if (!mo) return null;
    if (mm[4] !== undefined && mm[5] !== undefined) {
      const hr = Number(mm[4]);
      const mn = Number(mm[5]);
      if (mn < 0 || mn > 59) return null;
      if (mm[6]) {
        if (hr < 1 || hr > 12) return null;
      } else if (hr < 0 || hr > 23) {
        return null;
      }
    }
    return validIsoDate(Number(mm[3]), mo, Number(mm[2]));
  }
  return null;
}

function parseTypedValue(raw: string, dtype: string): unknown {
  const dt = dtype.toLowerCase();
  if (dt.endsWith("[]")) {
    const base = dt.slice(0, -2);
    return raw.split(";").map((p) => p.trim()).filter(Boolean).map((p) => parseTypedValue(p, base));
  }
  if (dt === "int" || dt === "long" || dt === "short" || dt === "byte") {
    if (/^[+-]?\d+$/.test(raw.trim())) {
      const n = Number(raw.trim());
      if (Number.isSafeInteger(n)) return n;
    }
    return raw;
  }
  if (dt === "float" || dt === "double") {
    const n = Number(raw.trim());
    if (raw.trim() !== "" && Number.isFinite(n)) return n;
    return raw;
  }
  if (dt === "boolean" || dt === "bool") {
    const low = raw.toLowerCase();
    if (low === "true" || low === "1" || low === "yes") return true;
    if (low === "false" || low === "0" || low === "no") return false;
    return raw;
  }
  if (dt === "date" || dt === "datetime") {
    return parseDate(raw) || raw;
  }
  return raw;
}

function parseNotionScalar(raw: string): unknown {
  const s = raw.trim();
  if (!s) return null;
  const dt = parseDate(s);
  if (dt !== null && !ISO_PARTIAL_RE.test(s)) return dt;
  const cm = CURRENCY_RE.exec(s);
  if (cm) {
    const whole = cm[1]!.replace(/,/g, "");
    if (cm[2]) return Number(`${whole}.${cm[2]}`);
    return Number.parseInt(whole, 10);
  }
  const pm = PERCENT_RE.exec(s);
  if (pm) {
    const num = Number.parseFloat(pm[1]!) / 100.0;
    if (num === 0.0) return 0;
    if (num === 1.0) return 1;
    return Number(num.toFixed(6));
  }
  if (INT_RE.test(s)) return Number.parseInt(s, 10);
  if (FLOAT_RE.test(s)) return Number.parseFloat(s);
  const low = s.toLowerCase();
  if (low === "true") return true;
  if (low === "false") return false;
  return s;
}

function parsePlainScalar(raw: string): unknown {
  const s = raw.trim();
  if (!s) return null;
  if (INT_RE.test(s)) return Number.parseInt(s, 10);
  if (FLOAT_RE.test(s)) return Number.parseFloat(s);
  const low = s.toLowerCase();
  if (low === "true") return true;
  if (low === "false") return false;
  return s;
}

function extractNotionRelations(cell: string): string[] {
  const matches = [...cell.matchAll(NOTION_URL_RE)];
  if (!matches.length) return [];
  const titles: string[] = [];
  let pos = 0;
  for (const m of matches) {
    const idx = m.index ?? 0;
    let chunk = cell.slice(pos, idx).trim();
    if (chunk.startsWith(",")) chunk = chunk.slice(1).trim();
    if (chunk) titles.push(chunk);
    pos = idx + m[0].length;
  }
  return titles;
}

function stemOf(rel: string): string {
  const base = rel.includes("/") ? rel.slice(rel.lastIndexOf("/") + 1) : rel;
  const dot = base.lastIndexOf(".");
  return dot > 0 ? base.slice(0, dot) : base;
}

function suffixOf(rel: string): string {
  const base = rel.includes("/") ? rel.slice(rel.lastIndexOf("/") + 1) : rel;
  const dot = base.lastIndexOf(".");
  return dot > 0 ? base.slice(dot).toLowerCase() : "";
}

function cleanNotionStem(rel: string): string {
  const stem = stemOf(rel);
  const cleaned = stem.replace(NOTION_STEM_HEX_RE, "").trim();
  return cleaned || stem;
}

function parseCsvRecords(text: string): string[][] {
  const records: string[][] = [];
  const n = text.length;
  let i = 0;
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  let atFieldStart = true;

  while (i < n) {
    const ch = text[i]!;
    if (inQuotes) {
      if (ch === '"') {
        if (i + 1 < n && text[i + 1] === '"') {
          field += '"';
          i += 2;
        } else {
          inQuotes = false;
          i++;
        }
      } else {
        field += ch;
        i++;
      }
      continue;
    }
    if (atFieldStart && ch === '"') {
      inQuotes = true;
      atFieldStart = false;
      i++;
      continue;
    }
    if (ch === ",") {
      row.push(field);
      field = "";
      atFieldStart = true;
      i++;
      continue;
    }
    if (ch === "\r" || ch === "\n") {
      row.push(field);
      field = "";
      atFieldStart = true;
      if (row.length > 1 || row[0] !== "") records.push(row);
      row = [];
      if (ch === "\r" && i + 1 < n && text[i + 1] === "\n") i += 2;
      else i++;
      continue;
    }
    field += ch;
    atFieldStart = false;
    i++;
  }
  if (!atFieldStart || row.length > 0) {
    row.push(field);
    if (row.length > 1 || row[0] !== "") records.push(row);
  }
  return records;
}

function parseCsvRows(text: string): { headers: string[]; rows: Array<Record<string, string>> } {
  if (!text) return { headers: [], rows: [] };
  const records = parseCsvRecords(text);
  if (!records.length) return { headers: [], rows: [] };
  const headers = records[0]!;
  if (!headers.length || (headers.length === 1 && headers[0] === "")) {
    return { headers: [], rows: [] };
  }
  const rows: Array<Record<string, string>> = [];
  for (let r = 1; r < records.length; r++) {
    const fields = records[r]!;
    const cleaned: Record<string, string> = {};
    let hasNonEmpty = false;
    for (let c = 0; c < headers.length; c++) {
      const k = headers[c]!;
      const v = c < fields.length ? fields[c]! : "";
      cleaned[k] = v;
      if (v.trim()) hasNonEmpty = true;
    }
    if (hasNonEmpty) rows.push(cleaned);
  }
  return { headers, rows };
}

function classifyCsv(headers: string[], rows: Array<Record<string, string>>, rel: string): string {
  const roles = new Set<string>();
  for (const h of headers) {
    const m = TYPED_COL_RE.exec(h.trim());
    if (m) roles.add(m[2]!.toUpperCase());
  }
  if (roles.has("START_ID") && roles.has("END_ID")) return "edges";
  if (roles.has("ID") || roles.has("LABEL")) return "nodes";
  for (const row of rows.slice(0, 50)) {
    for (const val of Object.values(row)) {
      if (NOTION_URL_TEST_RE.test(val)) return "notion";
    }
  }
  const low = new Set(headers.map((h) => h.trim().toLowerCase()));
  const stem = stemOf(rel).toLowerCase();
  if ((low.has("from") && low.has("to")) || (low.has("source") && low.has("target"))
      || (low.has("start_id") && low.has("end_id"))) {
    if (stem.startsWith("edge") || stem.startsWith("rel") || stem.startsWith("link")
        || low.has("type") || low.has("relation")) {
      return "edges";
    }
  }
  if (low.has("id") && (stem.startsWith("node") || low.has("label") || low.has("labels"))) {
    return "nodes";
  }
  return "table";
}

function isJsonNodelink(data: unknown): data is Record<string, unknown> {
  if (!isPlainObject(data)) return false;
  return Array.isArray(data.nodes) && (Array.isArray(data.edges) || Array.isArray(data.links));
}

type CsvItem = { rel: string; headers: string[]; rows: Array<Record<string, string>>; kind: string };
type JsonItem = { rel: string; data: unknown };

function detectAndParseCsvGraph(
  namespace: string,
  csvFiles: CsvItem[],
  skipped: Array<{ path: string; reason: string }>,
): SourceGraphJSON {
  const nodes: SourceNodeJSON[] = [];
  const edges: SourceEdgeJSON[] = [];
  const duplicates: Array<Record<string, unknown>> = [];
  const dangling: Array<Record<string, unknown>> = [];
  const typeColumns: Record<string, string[]> = {};
  const seenIds = new Map<string, SourceNodeJSON>();

  const nodeFiles = csvFiles.filter((it) => it.kind === "nodes" || it.kind === "table");
  const edgeFiles = csvFiles.filter((it) => it.kind === "edges");

  for (const { rel, headers, rows } of nodeFiles) {
    let idCol: string | null = null;
    let labelCol: string | null = null;
    let hasTypedHeaders = false;
    const propCols: Array<[string, string, string | null]> = [];
    for (const h of headers) {
      const hs = h.trim();
      const m = TYPED_COL_RE.exec(hs);
      if (m) {
        hasTypedHeaders = true;
        const role = m[2]!.toUpperCase();
        if (role === "ID") { idCol = h; continue; }
        if (role === "LABEL") { labelCol = h; continue; }
        if (role === "IGNORE") continue;
        propCols.push([h, m[1]!.trim() || hs, m[2]!]);
      } else {
        const low = hs.toLowerCase();
        if (low === "id" && idCol === null) idCol = h;
        else if ((low === "label" || low === "labels" || low === "type") && labelCol === null) labelCol = h;
        else propCols.push([h, hs, null]);
      }
    }
    const defaultType = cleanNotionStem(rel);
    for (let i = 0; i < rows.length; i++) {
      const idx = i + 2;
      const row = rows[i]!;
      let sid = (idCol ? row[idCol] || "" : "").trim();
      if (!sid) sid = `${defaultType}:${idx}`;
      const rawLabels = (labelCol ? row[labelCol] || "" : "").trim();
      const labels = rawLabels ? rawLabels.split(";").map((x) => x.trim()).filter(Boolean) : [defaultType];
      const stype = labels[0]!;
      const props: Record<string, unknown> = {};
      if (!typeColumns[stype]) typeColumns[stype] = [];
      const colsSeen = typeColumns[stype]!;
      for (const [rawH, name, dtype] of propCols) {
        const rawVal = (row[rawH] || "").trim();
        if (!rawVal) continue;
        if (!colsSeen.includes(name)) colsSeen.push(name);
        props[name] = dtype !== null ? parseTypedValue(rawVal, dtype)
          : hasTypedHeaders ? rawVal : parsePlainScalar(rawVal);
      }
      let title = "";
      for (const cand of ["name", "title", "Name", "Title"]) {
        const v = props[cand];
        if (typeof v === "string" && v.trim()) {
          title = v.trim();
          break;
        }
      }
      if (!title) title = sid;
      if (seenIds.has(sid)) {
        duplicates.push({ id: sid, type: stype, file: rel, row: idx });
        continue;
      }
      const node: SourceNodeJSON = {
        source_id: sid,
        source_type: stype,
        title,
        props,
        labels,
        tags: labels.slice(1),
        topic: null,
        date: null,
        origin: rel,
      };
      seenIds.set(sid, node);
      nodes.push(node);
    }
  }

  for (const { rel, headers, rows } of edgeFiles) {
    let startCol: string | null = null;
    let endCol: string | null = null;
    let typeCol: string | null = null;
    let hasTypedHeaders = false;
    const propCols: Array<[string, string, string | null]> = [];
    for (const h of headers) {
      const hs = h.trim();
      const m = TYPED_COL_RE.exec(hs);
      if (m) {
        hasTypedHeaders = true;
        const role = m[2]!.toUpperCase();
        if (role === "START_ID") { startCol = h; continue; }
        if (role === "END_ID") { endCol = h; continue; }
        if (role === "TYPE") { typeCol = h; continue; }
        if (role === "IGNORE") continue;
        propCols.push([h, m[1]!.trim() || hs, m[2]!]);
      } else {
        const low = hs.toLowerCase();
        if ((low === "from" || low === "source" || low === "start_id") && startCol === null) startCol = h;
        else if ((low === "to" || low === "target" || low === "end_id") && endCol === null) endCol = h;
        else if ((low === "type" || low === "relation" || low === "label") && typeCol === null) typeCol = h;
        else propCols.push([h, hs, null]);
      }
    }
    for (let i = 0; i < rows.length; i++) {
      const idx = i + 2;
      const row = rows[i]!;
      const src = (startCol ? row[startCol] || "" : "").trim();
      const dst = (endCol ? row[endCol] || "" : "").trim();
      const rtype = (typeCol ? row[typeCol] || "" : "").trim() || "relates_to";
      if (!src || !dst) continue;
      const props: Record<string, unknown> = {};
      for (const [rawH, name, dtype] of propCols) {
        const rawVal = (row[rawH] || "").trim();
        if (!rawVal) continue;
        props[name] = dtype !== null ? parseTypedValue(rawVal, dtype)
          : hasTypedHeaders ? rawVal : parsePlainScalar(rawVal);
      }
      const srcNode = seenIds.get(src);
      const dstNode = seenIds.get(dst);
      if (!srcNode || !dstNode) {
        dangling.push({ from: src, to: dst, type: rtype, file: rel, row: idx });
        continue;
      }
      edges.push({
        src,
        dst,
        rel_type: rtype,
        props,
        src_type: srcNode.source_type,
        dst_type: dstNode.source_type,
        origin: rel,
      });
    }
  }

  return {
    fmt: "csv_graph",
    namespace,
    nodes,
    edges,
    duplicates,
    back_columns: [],
    dangling_edges: dangling,
    skipped_files: skipped,
    type_columns: typeColumns,
  };
}

function isMultiselectColumn(values: string[]): boolean {
  const nonEmpty = values.map((v) => v.trim()).filter(Boolean);
  if (!nonEmpty.length) return false;
  let commaRows = 0;
  for (const val of nonEmpty) {
    if (parseDate(val) !== null) return false;
    if (CURRENCY_RE.test(val) || val.startsWith("http://") || val.startsWith("https://")) return false;
    if (val.endsWith(".") || val.endsWith("!") || val.endsWith("?")) return false;
    if (val.includes(", ")) {
      const parts = val.split(",").map((p) => p.trim());
      if (!parts.length || parts.some((p) => !p || p.length > 40 || p.includes("."))) return false;
      commaRows++;
    }
  }
  return commaRows > 0;
}

function pickTitleColumn(headers: string[], rows: Array<Record<string, string>>, relCols: Set<string>): string | null {
  for (const h of headers) {
    if (!relCols.has(h) && (h.trim().toLowerCase() === "name" || h.trim().toLowerCase() === "title")) {
      return h;
    }
  }
  for (const h of headers) {
    if (relCols.has(h)) continue;
    const vals = rows.map((r) => (r[h] || "").trim()).filter(Boolean);
    if (!vals.length) continue;
    if (vals.every((v) => parseDate(v) !== null)) continue;
    if (vals.every((v) => INT_RE.test(v) || FLOAT_RE.test(v) || CURRENCY_RE.test(v) || PERCENT_RE.test(v))) continue;
    if (vals.every((v) => v.startsWith("http://") || v.startsWith("https://"))) continue;
    return h;
  }
  return headers.length ? headers[0]! : null;
}

function cmpRank(
  a: [number, number, number, number, string, string],
  b: [number, number, number, number, string, string],
): number {
  for (let i = 0; i < 4; i++) {
    const da = a[i] as number;
    const db = b[i] as number;
    if (da !== db) return da < db ? -1 : 1;
  }
  const s1 = lexCmp(a[4], b[4]);
  if (s1 !== 0) return s1;
  return lexCmp(a[5], b[5]);
}

function parseNotionCsv(
  namespace: string,
  csvFiles: CsvItem[],
  skipped: Array<{ path: string; reason: string }>,
): SourceGraphJSON {
  const nodes: SourceNodeJSON[] = [];
  const duplicates: Array<Record<string, unknown>> = [];
  const dangling: Array<Record<string, unknown>> = [];
  const typeColumns: Record<string, string[]> = {};
  const byId = new Map<string, SourceNodeJSON>();
  const byTitle = new Map<string, SourceNodeJSON[]>();
  const dbRowCounts = new Map<string, number>();
  const rawRelEntries: Array<[string, string, string, string[], string, number]> = [];

  for (const { rel, headers, rows } of csvFiles) {
    const db = cleanNotionStem(rel);
    dbRowCounts.set(db, rows.length);
    const relCols = new Set(headers.filter((h) => rows.some((r) => NOTION_URL_TEST_RE.test(r[h] || ""))));
    const titleCol = pickTitleColumn(headers, rows, relCols);
    const propHeaders = headers.filter((h) => !relCols.has(h));
    const multiCols = new Set(
      propHeaders.filter((h) => h !== titleCol && isMultiselectColumn(rows.map((r) => r[h] || ""))),
    );
    typeColumns[db] = propHeaders.filter((h) => h !== titleCol);
    const sortedRelCols = [...relCols].sort(lexCmp);

    for (let i = 0; i < rows.length; i++) {
      const idx = i + 2;
      const row = rows[i]!;
      const title = (titleCol ? row[titleCol] || "" : "").trim() || `${db}-${idx}`;
      const sid = `${db.toLowerCase()}:${title}`;
      if (byId.has(sid)) {
        duplicates.push({ id: sid, type: db, file: rel, row: idx });
        continue;
      }
      const props: Record<string, unknown> = {};
      for (const h of propHeaders) {
        if (h === titleCol) continue;
        const raw = (row[h] || "").trim();
        if (!raw) continue;
        if (multiCols.has(h)) {
          props[h] = raw.split(",").map((p) => p.trim()).filter(Boolean);
        } else {
          const val = parseNotionScalar(raw);
          if (val !== null) props[h] = val;
        }
      }
      const node: SourceNodeJSON = {
        source_id: sid,
        source_type: db,
        title,
        props,
        labels: [db],
        tags: [],
        topic: null,
        date: null,
        origin: rel,
      };
      byId.set(sid, node);
      const tkey = casefold(title);
      const arr = byTitle.get(tkey) || [];
      arr.push(node);
      byTitle.set(tkey, arr);
      nodes.push(node);

      for (const h of sortedRelCols) {
        const cell = (row[h] || "").trim();
        if (!cell) continue;
        const targets = extractNotionRelations(cell);
        if (targets.length) rawRelEntries.push([db, h, sid, targets, rel, idx]);
      }
    }
  }

  const grouped = new Map<string, { db: string; col: string; edges: SourceEdgeJSON[] }>();
  const rowCounts = new Map<string, Map<string, number>>();
  const keyOf = (db: string, col: string) => `${db}\u0000${col}`;

  for (const [db, col, sid, targets, rel, idx] of rawRelEntries) {
    const k = keyOf(db, col);
    for (const targetTitle of targets) {
      const cands = byTitle.get(casefold(targetTitle)) || [];
      if (!cands.length) {
        dangling.push({ from: sid, to: targetTitle, type: col, file: rel, row: idx });
        continue;
      }
      const dst = cands[0]!;
      let grp = grouped.get(k);
      if (!grp) {
        grp = { db, col, edges: [] };
        grouped.set(k, grp);
      }
      grp.edges.push({
        src: sid,
        dst: dst.source_id,
        rel_type: col,
        props: {},
        src_type: db,
        dst_type: dst.source_type,
        origin: rel,
      });
      let rc = rowCounts.get(k);
      if (!rc) {
        rc = new Map<string, number>();
        rowCounts.set(k, rc);
      }
      rc.set(sid, (rc.get(sid) || 0) + 1);
    }
  }

  const keys = [...grouped.keys()].sort((a, b) => {
    const ga = grouped.get(a)!;
    const gb = grouped.get(b)!;
    return lexCmp(ga.db, gb.db) || lexCmp(ga.col, gb.col);
  });
  const pairSets = new Map<string, Set<string>>();
  for (const k of keys) {
    pairSets.set(k, new Set(grouped.get(k)!.edges.map((e) => `${e.src}\u0000${e.dst}`)));
  }

  const backSet = new Set<string>();
  const backColumns: Array<Record<string, unknown>> = [];
  const rankOf = (k: string): [number, number, number, number, string, string] => {
    const { db, col } = grouped.get(k)!;
    const counts = [...(rowCounts.get(k)?.values() || [])];
    const maxPer = counts.length ? Math.max(...counts) : 0;
    const cov = counts.length / Math.max(1, dbRowCounts.get(db) || 1);
    return [maxPer > 1 ? 1 : 0, -cov, maxPer, col.length, db, col];
  };

  for (let i = 0; i < keys.length; i++) {
    const k1 = keys[i]!;
    const ps1 = pairSets.get(k1)!;
    if (backSet.has(k1) || !ps1.size) continue;
    const inv1 = new Set([...ps1].map((p) => {
      const [a, b] = p.split("\u0000");
      return `${b}\u0000${a}`;
    }));
    for (let j = i + 1; j < keys.length; j++) {
      const k2 = keys[j]!;
      const ps2 = pairSets.get(k2)!;
      if (backSet.has(k2) || ps2.size !== inv1.size) continue;
      let match = true;
      for (const p of inv1) {
        if (!ps2.has(p)) { match = false; break; }
      }
      if (!match) continue;
      const [keeper, back] = cmpRank(rankOf(k1), rankOf(k2)) <= 0 ? [k1, k2] : [k2, k1];
      backSet.add(back);
      const bk = grouped.get(back)!;
      const kp = grouped.get(keeper)!;
      backColumns.push({
        source_type: bk.db,
        column: bk.col,
        inverse_of: `${kp.db}.${kp.col}`,
        edges_deduplicated: bk.edges.length,
      });
      break;
    }
  }

  const edges: SourceEdgeJSON[] = [];
  for (const k of keys) {
    if (!backSet.has(k)) edges.push(...grouped.get(k)!.edges);
  }
  return {
    fmt: "notion_csv",
    namespace,
    nodes,
    edges,
    duplicates,
    back_columns: backColumns,
    dangling_edges: dangling,
    skipped_files: skipped,
    type_columns: typeColumns,
  };
}

function parseJsonNodelink(
  namespace: string,
  jsonFiles: JsonItem[],
  skipped: Array<{ path: string; reason: string }>,
): SourceGraphJSON {
  const rawNodes: Array<[Record<string, unknown>, string]> = [];
  const rawEdges: Array<[Record<string, unknown>, string]> = [];
  for (const { rel, data } of jsonFiles) {
    if (isJsonNodelink(data)) {
      for (const item of (data.nodes as unknown[]) || []) {
        if (isPlainObject(item)) rawNodes.push([item, rel]);
      }
      const edgeList = ("edges" in data ? data.edges : data.links) as unknown[];
      for (const item of edgeList || []) {
        if (isPlainObject(item)) rawEdges.push([item, rel]);
      }
    } else if (Array.isArray(data)) {
      const stem = stemOf(rel).toLowerCase();
      if (stem.startsWith("edge") || stem.startsWith("link") || stem.startsWith("rel")) {
        for (const item of data) if (isPlainObject(item)) rawEdges.push([item, rel]);
      } else if (stem.startsWith("node")) {
        for (const item of data) if (isPlainObject(item)) rawNodes.push([item, rel]);
      }
    }
  }

  const nodes: SourceNodeJSON[] = [];
  const edges: SourceEdgeJSON[] = [];
  const duplicates: Array<Record<string, unknown>> = [];
  const dangling: Array<Record<string, unknown>> = [];
  const typeColumns: Record<string, string[]> = {};
  const byId = new Map<string, SourceNodeJSON>();
  const nodeMeta = new Set([
    "id", "type", "kind", "label", "labels", "title", "name",
    "props", "properties", "tags", "domain", "topic", "date", "content_time",
  ]);
  const edgeMeta = new Set(["from", "source", "to", "target", "type", "relation", "label", "props", "properties"]);

  for (let i = 0; i < rawNodes.length; i++) {
    const idx = i + 1;
    const [item, rel] = rawNodes[i]!;
    let sid = item.id !== null && item.id !== undefined ? String(item.id).trim() : "";
    if (!sid) sid = `node:${idx}`;
    const rawLabels = item.labels;
    let labels: string[];
    let stype: string;
    if (Array.isArray(rawLabels) && rawLabels.length) {
      labels = rawLabels.map((x) => String(x).trim()).filter(Boolean);
      stype = String(item.type || item.kind || labels[0] || "Node").trim();
    } else {
      stype = String(item.type || item.kind || item.label || "Node").trim();
      labels = [stype];
    }
    const title = String(item.title || item.name || sid).trim();
    const props: Record<string, unknown> = {};
    const nested = isPlainObject(item.props) ? item.props : isPlainObject(item.properties) ? item.properties : {};
    Object.assign(props, nested);
    for (const [k, v] of Object.entries(item)) {
      if (!nodeMeta.has(k) && v !== null && v !== undefined && !(k in props)) {
        props[k] = v;
      }
    }
    if (!typeColumns[stype]) typeColumns[stype] = [];
    const cols = typeColumns[stype]!;
    for (const k of Object.keys(props)) {
      if (!cols.includes(k)) cols.push(k);
    }
    if (byId.has(sid)) {
      duplicates.push({ id: sid, type: stype, file: rel, row: idx });
      continue;
    }
    const tags = (Array.isArray(item.tags) ? item.tags : []).map((t) => String(t)).filter((t) => t.trim());
    for (const sec of labels.slice(1)) {
      if (!tags.includes(sec)) tags.push(sec);
    }
    const topicRaw = item.domain || item.topic;
    const dateRaw = item.date || item.content_time;
    const node: SourceNodeJSON = {
      source_id: sid,
      source_type: stype,
      title,
      props,
      labels,
      tags,
      topic: typeof topicRaw === "string" && topicRaw.trim() ? topicRaw.trim() : null,
      date: dateRaw !== null && dateRaw !== undefined ? parseDate(dateRaw) : null,
      origin: rel,
    };
    byId.set(sid, node);
    nodes.push(node);
  }

  for (let i = 0; i < rawEdges.length; i++) {
    const idx = i + 1;
    const [item, rel] = rawEdges[i]!;
    const src = String("from" in item ? (item.from ?? "") : (item.source ?? "")).trim();
    const dst = String("to" in item ? (item.to ?? "") : (item.target ?? "")).trim();
    const rtype = String(item.type || item.relation || item.label || "relates_to").trim();
    if (!src || !dst) continue;
    const props: Record<string, unknown> = {};
    const nested = isPlainObject(item.props) ? item.props : isPlainObject(item.properties) ? item.properties : {};
    Object.assign(props, nested);
    for (const [k, v] of Object.entries(item)) {
      if (!edgeMeta.has(k) && v !== null && v !== undefined && !(k in props)) {
        props[k] = v;
      }
    }
    const srcNode = byId.get(src);
    const dstNode = byId.get(dst);
    if (!srcNode || !dstNode) {
      dangling.push({ from: src, to: dst, type: rtype, file: rel, row: idx });
      continue;
    }
    edges.push({
      src,
      dst,
      rel_type: rtype,
      props,
      src_type: srcNode.source_type,
      dst_type: dstNode.source_type,
      origin: rel,
    });
  }

  return {
    fmt: "json_nodelink",
    namespace,
    nodes,
    edges,
    duplicates,
    back_columns: [],
    dangling_edges: dangling,
    skipped_files: skipped,
    type_columns: typeColumns,
  };
}

export function normalizeBrowserFiles(files: BrowserFile[]): { rootName: string; entries: Array<{ file: BrowserFile; rel: string }> } {
  const rawPaths = files.map((f) => (f.webkitRelativePath || f.name).replace(/\\/g, "/").replace(/^\/+/, ""));
  const firstSegments = new Set(rawPaths.map((p) => (p.includes("/") ? p.split("/")[0]! : "")));
  const hasSharedRoot = firstSegments.size === 1 && ![...firstSegments][0] ? false : firstSegments.size === 1;
  const rootName = hasSharedRoot ? [...firstSegments][0]! : "folder";

  type DirNode = { files: Array<{ file: BrowserFile; rel: string; name: string }>; dirs: Map<string, DirNode> };
  const root: DirNode = { files: [], dirs: new Map() };

  for (let i = 0; i < files.length; i++) {
    const full = rawPaths[i]!;
    const rel = hasSharedRoot && full.startsWith(rootName + "/") ? full.slice(rootName.length + 1) : full;
    if (!rel) continue;
    const parts = rel.split("/").filter(Boolean);
    if (parts.some((p) => p.startsWith("."))) continue;
    let cur = root;
    for (let d = 0; d < parts.length - 1; d++) {
      const seg = parts[d]!;
      let next = cur.dirs.get(seg);
      if (!next) {
        next = { files: [], dirs: new Map() };
        cur.dirs.set(seg, next);
      }
      cur = next;
    }
    cur.files.push({ file: files[i]!, rel: parts.join("/"), name: parts[parts.length - 1]! });
  }

  const ordered: Array<{ file: BrowserFile; rel: string }> = [];
  function walk(node: DirNode) {
    node.files.sort((a, b) => lexCmp(a.name, b.name));
    for (const f of node.files) ordered.push({ file: f.file, rel: f.rel });
    for (const dname of [...node.dirs.keys()].sort(lexCmp)) {
      walk(node.dirs.get(dname)!);
    }
  }
  walk(root);
  return { rootName, entries: ordered };
}

export async function parseGraphFiles(files: BrowserFile[], namespaceOverride?: string): Promise<SourceGraphJSON | null> {
  const { rootName, entries } = normalizeBrowserFiles(files);
  const namespace = slugify(namespaceOverride || rootName);
  const skipped: Array<{ path: string; reason: string }> = [];
  const csvItems: CsvItem[] = [];
  const jsonItems: JsonItem[] = [];
  const decoder = new TextDecoder("utf-8", { fatal: true });

  for (const { file, rel } of entries) {
    const base = rel.includes("/") ? rel.slice(rel.lastIndexOf("/") + 1) : rel;
    if (base === DEFAULT_MAPPING_FILE) continue;
    const suf = suffixOf(rel);
    if (suf === ".csv") {
      let text: string;
      try {
        const buf = await file.arrayBuffer();
        text = decoder.decode(buf).replace(/^\uFEFF/, "");
      } catch (e: unknown) {
        const errName = (e as Error)?.name === "TypeError" ? "UnicodeDecodeError" : ((e as Error)?.name || "Error");
        skipped.push({ path: rel, reason: `unreadable csv: ${errName}` });
        continue;
      }
      const { headers, rows } = parseCsvRows(text);
      if (!headers.length) {
        skipped.push({ path: rel, reason: "empty csv" });
        continue;
      }
      csvItems.push({ rel, headers, rows, kind: classifyCsv(headers, rows, rel) });
    } else if (suf === ".json") {
      let data: unknown;
      try {
        const buf = await file.arrayBuffer();
        const text = decoder.decode(buf).replace(/^\uFEFF/, "");
        data = JSON.parse(text);
      } catch (e: unknown) {
        const errName = (e as Error)?.name === "TypeError" ? "UnicodeDecodeError" : ((e as Error)?.name || "Error");
        skipped.push({ path: rel, reason: `unreadable json: ${errName}` });
        continue;
      }
      if (isPlainObject(data) && "types" in data && "relations" in data && "version" in data) {
        continue;
      }
      jsonItems.push({ rel, data });
    }
  }

  if (csvItems.length) {
    const kinds = new Set(csvItems.map((it) => it.kind));
    if (kinds.has("edges") || kinds.has("nodes")) {
      return detectAndParseCsvGraph(namespace, csvItems, skipped);
    }
    return parseNotionCsv(namespace, csvItems, skipped);
  }

  const nodelink = jsonItems.filter((it) => {
    if (isJsonNodelink(it.data)) return true;
    if (Array.isArray(it.data)) {
      const stem = stemOf(it.rel).toLowerCase();
      return stem.startsWith("node") || stem.startsWith("edge") || stem.startsWith("link") || stem.startsWith("rel");
    }
    return false;
  });
  if (nodelink.length) {
    return parseJsonNodelink(namespace, nodelink, skipped);
  }
  return null;
}
