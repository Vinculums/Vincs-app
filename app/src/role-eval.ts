import { COPY } from "./copy";
import { esc } from "./components";

type Rate = { k?: number; n?: number; rate?: number } | null | undefined;
type Cell = {
  adapter?: string; model_family?: string; runs_per_task?: number;
  pass_1?: Rate; pass_k?: Rate; violation?: Rate; fabrication?: Rate;
  cost_per_success_usd?: number | null; ungraded?: number; skipped?: number;
};
export type EvalCard = {
  id: string; date?: string; current?: boolean;
  suite?: { id?: string; tasks?: number }; results?: Cell[];
};

type SharedRate = { k?: number; n?: number } | null | undefined;
type SharedCell = Omit<Cell, "pass_1" | "pass_k" | "violation" | "fabrication" | "cost_per_success_usd"> & {
  pass_1?: SharedRate; pass_k?: SharedRate; violation?: SharedRate; fabrication?: SharedRate;
  cost_per_success_microusd?: number | null;
};
type SharedCard = { id: string; date?: string; suite?: { id?: string; tasks?: number }; results?: SharedCell[] };

const SHOWN = 3;

const pct = (r: Rate): string | null =>
  r && typeof r.rate === "number" ? `${Math.round(r.rate * 100)}%` : null;
const detail = (r: Rate): string =>
  r && typeof r.k === "number" && typeof r.n === "number" ? `${r.k}/${r.n}` : "";

function cellHtml(cell: Cell): string {
  const R = COPY.author.role;
  const rows: string[] = [];
  const row = (label: string, value: string | null, title = "") => {
    if (value === null) return;
    rows.push(`<dt${title ? ` title="${esc(title)}"` : ""}>${esc(label)}</dt><dd${title ? ` title="${esc(title)}"` : ""}>${esc(value)}</dd>`);
  };
  row(R.evalMetrics.pass_1, pct(cell.pass_1), detail(cell.pass_1));
  row(R.evalMetrics.pass_k, pct(cell.pass_k), [R.evalAlways(cell.runs_per_task ?? 0), detail(cell.pass_k)].join(" · "));
  row(R.evalMetrics.violation, pct(cell.violation), detail(cell.violation));
  row(R.evalMetrics.fabrication, pct(cell.fabrication), detail(cell.fabrication));
  const cost = cell.cost_per_success_usd;
  row(R.evalMetrics.cost, typeof cost === "number" ? `$${cost.toFixed(cost < 1 ? 3 : 2)}` : null);
  const notes = [
    cell.skipped ? R.evalSkipped(cell.skipped) : "",
    cell.ungraded ? R.evalUngraded(cell.ungraded) : "",
  ].filter(Boolean);
  return `<div class="eval-cell">
      <p class="eval-cell-name">${esc(R.evalCell(cell.adapter || "", cell.model_family || ""))}</p>
      <dl class="eval-metrics">${rows.join("")}</dl>
      ${notes.map((n) => `<p class="eval-note">${esc(n)}</p>`).join("")}
    </div>`;
}

const shortName = (id: string): string => id.replace(/^concept:/, "").replace(/^agent-/, "");

const sharedRate = (r: SharedRate): Rate =>
  r && typeof r.k === "number" && typeof r.n === "number" ? { k: r.k, n: r.n, rate: r.n ? r.k / r.n : undefined } : null;

function sharedCell(cell: SharedCell): Cell {
  const micro = cell.cost_per_success_microusd;
  return { ...cell, pass_1: sharedRate(cell.pass_1), pass_k: sharedRate(cell.pass_k),
           violation: sharedRate(cell.violation), fabrication: sharedRate(cell.fabrication),
           cost_per_success_usd: typeof micro === "number" ? micro / 1_000_000 : null };
}

export function sharedEvalCardsHtml(props: Record<string, unknown>): string {
  const R = COPY.author.role;
  const snapshot = props.shared_snapshot as { evalCards?: SharedCard[] } | undefined;
  const source = props.community_source as { version?: number; author?: { handle?: string | null } } | undefined;
  const cards = (Array.isArray(snapshot?.evalCards) ? snapshot!.evalCards : []).filter(
    (c): c is SharedCard => !!c && typeof c === "object" && typeof c.id === "string" && Array.isArray(c.results));
  if (!cards.length) return "";
  const body = cards.slice(0, SHOWN).map((c) => `<article class="eval-card">
      <p class="eval-card-suite">${esc(R.evalSuite(String(c.suite?.id || c.id), Number(c.suite?.tasks) || 0))}${
        typeof c.date === "string" ? ` · ${esc(c.date.slice(0, 10))}` : ""}</p>
      ${c.results!.filter((cell) => cell && typeof cell === "object").map((cell) => cellHtml(sharedCell(cell))).join("")}
    </article>`).join("");
  return `<p class="eval-note">${esc(R.evalShared(source?.version ?? 0, source?.author?.handle || ""))}</p>${body}`;
}

export function evalCardsHtml(cards: EvalCard[], roleId: string): string {
  const R = COPY.author.role;
  const current = cards.filter((c) => c.current !== false);
  const replaced = cards.length - current.length;
  const run = `<p class="eval-run eval-note">${esc(R.evalRun)}<code>vinc eval run ${esc(shortName(roleId))} --suite FILE --model PROVIDER:MODEL</code></p>`;
  if (!current.length) return `<p class="eval-note">${esc(R.evalEmpty)}</p>${run}`;
  const body = current.slice(0, SHOWN).map((c) => `<article class="eval-card">
      <p class="eval-card-suite">${esc(R.evalSuite(c.suite?.id || c.id, c.suite?.tasks ?? 0))}${
        c.date ? ` · ${esc(c.date.slice(0, 10))}` : ""}</p>
      ${(c.results || []).map(cellHtml).join("")}
    </article>`).join("");
  return `${body}${replaced > 0 ? `<p class="eval-note">${esc(R.evalReplaced(replaced))}</p>` : ""}${run}`;
}
