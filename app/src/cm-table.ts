export type TableRow = { line: number; cells: string[] };

export const isDelimLine = (s: string): boolean => /^[\s|:-]+$/.test(s) && s.includes("--");

export function splitCells(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
  return s.split(/(?<!\\)\|/).map((c) => c.replace(/\\\|/g, "|").trim());
}

const cellSource = (text: string): string =>
  text.replace(/\r?\n/g, " ").replace(/\|/g, "\\|").trim();

export function tableRows(src: string): TableRow[] {
  const out: TableRow[] = [];
  src.split("\n").forEach((text, line) => {
    if (!text.trim() || (out.length === 1 && isDelimLine(text))) return;
    out.push({ line, cells: splitCells(text) });
  });
  return out;
}

export const columnCount = (src: string): number => tableRows(src)[0]?.cells.length ?? 0;

function joinRow(cells: string[], like: string): string {
  const indent = /^\s*/.exec(like)?.[0] ?? "";
  const t = like.trim();
  const lead = t.startsWith("|"), tail = t.endsWith("|") && !t.endsWith("\\|");
  return `${indent}${lead ? "| " : ""}${cells.map(cellSource).join(" | ")}${tail ? " |" : ""}`;
}

export function setCell(src: string, row: number, col: number, text: string): string {
  const rows = tableRows(src);
  const r = rows[row];
  if (!r || col < 0) return src;
  const cells = r.cells.slice();
  while (cells.length <= col) cells.push("");
  cells[col] = text;
  const lines = src.split("\n");
  lines[r.line] = joinRow(cells, lines[r.line]);
  return lines.join("\n");
}

export function addRow(src: string): string {
  const rows = tableRows(src);
  const last = rows[rows.length - 1];
  if (!last) return src;
  const lines = src.split("\n");
  const row = joinRow(Array.from({ length: rows[0].cells.length }, () => ""), lines[last.line]);
  lines.splice(last.line + 1, 0, row);
  return lines.join("\n");
}
