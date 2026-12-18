import { POLICY_ID_PREFIX, withoutPrefix } from "./agent-ids";

export type Props = Record<string, unknown>;
export type Kind = "tool" | "capability" | "person_only" | "never" | "gate";
export type Origin = "agent" | "procedure" | string;
export interface Item { kind: Kind; item: string; origin: Origin }
export interface PolicyRule { id: string; rule: Props }

const strs = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);
const nested = (v: unknown, key: string): string[] =>
  (v && typeof v === "object" && !Array.isArray(v) ? strs((v as Record<string, unknown>)[key]) : []);
const actions = (v: unknown): string[] => (Array.isArray(v) ? v.map((x) =>
  (x && typeof x === "object" ? String((x as Record<string, unknown>).action ?? "") : String(x ?? ""))).filter(Boolean) : []);
const gateIds = (v: unknown): string[] => (Array.isArray(v) ? v.map((g) =>
  (g && typeof g === "object" ? String((g as Record<string, unknown>).id ?? "") : "")).filter(Boolean) : []);

export function listsOf(p: Props): Record<Kind, string[]> {
  return { tool: strs(p.disallowed_tools), capability: nested(p.capabilities, "deny"), person_only: actions(p.person_only),
           never: strs(p.never), gate: gateIds(p.gates) };
}

const KINDS: Kind[] = ["tool", "capability", "person_only", "never", "gate"];

export function compose(agent: Props, procedure: Props | null, policies: PolicyRule[] = []): Item[] {
  const out: Item[] = [];
  const seen = new Set<string>();
  const add = (src: Record<Kind, string[]>, origin: Origin) => {
    for (const kind of KINDS) for (const item of src[kind]) {
      const k = `${kind}\u0000${item}`;
      if (!seen.has(k)) { seen.add(k); out.push({ kind, item, origin }); }
    }
  };
  add(listsOf(agent), "agent");
  if (procedure) {
    add(listsOf(procedure), "procedure");
    for (const p of policies) add(listsOf(p.rule || {}), p.id);
  }
  return out;
}

export function repeats(agent: Props, procedure: Props): { kind: Kind; item: string }[] {
  const a = listsOf(agent), p = listsOf(procedure);
  return KINDS.flatMap((kind) => p[kind].filter((item) => a[kind].includes(item)).map((item) => ({ kind, item })));
}

export function repeatedInField(agent: Props, kind: Kind, values: string[]): string[] {
  const have = listsOf(agent)[kind];
  return values.map((v) => v.trim()).filter((v) => v && have.includes(v));
}

export interface MapAgent { id: string; title: string; tier?: string }
export interface MapProcedure { id: string; title: string; agent: string; policies: string[] }
export interface MapPolicy { id: string; title: string }
export interface MapDecision { id: string; title: string; domain: string }
export interface ReadAgent extends MapAgent {
  mission: string;
  props: Props;
  domain: string;
  decisions: string[];
  createdAt?: string;
  rev?: number;
  recentRuns30d?: number | null;
  lastRunAt?: string | null;
}
export interface ReadProcedure extends MapProcedure { one_liner: string; props: Props; domain: string; rev: number; decisions: string[] }
export interface ReadPolicy extends MapPolicy { rule: Props; domain: string }
export type RoleRelationType = "PREREQUISITE_OF" | "RELATED_TO" | "RETURNS_TO";
export interface MapRelation { from: string; to: string; type: RoleRelationType }
export interface AgentReads { agents: ReadAgent[]; procedures: ReadProcedure[]; policies: Map<string, ReadPolicy>; decisions: Map<string, MapDecision>;
                              relations: MapRelation[] }

const idList = (v: unknown): string[] => strs(v).filter((x) => x.startsWith("decision:"));
export const isPolicyId = (id: string): boolean => id.startsWith(POLICY_ID_PREFIX);

const ROLE_SUFFIX = /\s\(\p{Lu}[\p{L}\p{N}-]*(?:\s\p{Lu}[\p{L}\p{N}-]*)*\sprocedure\)$/u;
const ROLE_RELATIONS: RoleRelationType[] = ["PREREQUISITE_OF", "RELATED_TO", "RETURNS_TO"];
const recordOf = (raw: unknown) => (raw && typeof raw === "object" ? raw : {}) as Record<string, any>;
const proceduresOf = (got: Record<string, any>): any[] => (got.executed && Array.isArray(got.procedures) ? got.procedures : []);

export function readAgents(roles: { id: string; title: string; domain?: string; mission?: string }[], reads: unknown[]): AgentReads {
  const out: AgentReads = { agents: [], procedures: [], policies: new Map(), decisions: new Map(), relations: [] };
  const got = roles.map((_, i) => recordOf(reads[i]));
  const onMap = new Set(roles.map((r) => r.id)), related = new Set<string>();
  roles.forEach((role, i) => {
    const g = got[i], procs = proceduresOf(g);
    const node = g.node || {};
    const props = (node.props || {}) as Props;
    const createdAt = String(node.temporal?.created_at || node.created_at || node.created || "");
    const rev = typeof node.rev === "number" ? node.rev : (node.rev != null && !Number.isNaN(Number(node.rev)) ? Number(node.rev) : undefined);
    const recentRuns30d = typeof g.run_stats?.recent_runs_30d === "number" ? g.run_stats.recent_runs_30d : null;
    const lastRunAt = typeof g.run_stats?.last_run_at === "string" && g.run_stats.last_run_at ? g.run_stats.last_run_at : null;
    out.agents.push({ id: role.id, title: node.title || role.title, tier: String(props.tier || ""),
                      mission: String(props.mission || node.one_liner || role.mission || ""), props, domain: String(node.domain || role.domain || ""),
                      decisions: idList(g.agent_decisions), createdAt, rev, recentRuns30d, lastRunAt });
    for (const p of procs) out.procedures.push({ id: p.id, agent: role.id, policies: Array.isArray(p.policies) ? p.policies : [],
      decisions: idList(p.decisions).filter((id) => !isPolicyId(id)),
      title: String(p.title || p.id).replace(ROLE_SUFFIX, ""), one_liner: String(p.one_liner || ""),
      props: (p.props || {}) as Props, domain: String(p.domain || ""), rev: Number(p.rev) });
    for (const pol of Array.isArray(g.policies) ? g.policies : [])
      out.policies.set(pol.id, { id: pol.id, title: pol.title || policySlug(pol.id), rule: pol.rule || {}, domain: String(pol.domain || "") });
    for (const d of Array.isArray(g.decisions) ? g.decisions : [])
      if (d && typeof d.id === "string") out.decisions.set(d.id, { id: d.id, title: String(d.title || d.id), domain: String(d.domain || "") });
    for (const e of Array.isArray(g.relations) ? g.relations : []) {
      const from = String(e?.from || ""), to = String(e?.to || ""), type = String(e?.type || "") as RoleRelationType, key = `${from}\u0000${to}\u0000${type}`;
      if (from === to || !onMap.has(from) || !onMap.has(to) || !ROLE_RELATIONS.includes(type) || related.has(key)) continue;
      related.add(key);
      out.relations.push({ from, to, type });
    }
  });
  return out;
}
export interface AgentLinks { procedures: string[]; policies: string[] }
export function agentLinks(agent: { id: string; decisions?: string[] }, procedures: MapProcedure[]): AgentLinks {
  const own = procedures.filter((p) => p.agent === agent.id);
  const policies = [...(agent.decisions || []).filter(isPolicyId), ...own.flatMap((p) => p.policies)];
  return { procedures: own.map((p) => p.id), policies: [...new Set(policies)] };
}
export function policyLinks(policyId: string, procedures: MapProcedure[]): { procedures: string[]; agents: string[] } {
  const on = procedures.filter((p) => p.policies.includes(policyId));
  return { procedures: [...new Set(on.map((p) => p.id))], agents: [...new Set(on.map((p) => p.agent))] };
}
export interface Rect { x0: number; x1: number; y0: number; y1: number }
export interface MapText { x: number; y: number; anchor: "start" | "end" | "middle"; lines: string[] }
export interface MapNode { id: string; kind: "agent" | "procedure" | "policy"; x: number; y: number; r: number;
                           label: string; anchor: "start" | "end" | "middle"; text: MapText }
export interface MapLink { from: string; to: string; type: RoleRelationType | "ABOUT"; bend?: number; soft?: boolean; via?: { x: number; y: number } }

export function bentPoint(a: { x: number; y: number }, b: { x: number; y: number }, bend: number, t: number): { x: number; y: number } {
  const L = Math.hypot(b.x - a.x, b.y - a.y) || 1, cx = (a.x + b.x) / 2 - (b.y - a.y) / L * bend, cy = (a.y + b.y) / 2 + (b.x - a.x) / L * bend;
  const u = 1 - t;
  return { x: u * u * a.x + 2 * u * t * cx + t * t * b.x, y: u * u * a.y + 2 * u * t * cy + t * t * b.y };
}
export function viaPoint(a: { x: number; y: number }, via: { x: number; y: number }, b: { x: number; y: number }, t: number): { x: number; y: number } {
  const u = 1 - t;
  return { x: u * u * a.x + 2 * u * t * via.x + t * t * b.x, y: u * u * a.y + 2 * u * t * via.y + t * t * b.y };
}
const BENDS = [0, ...[1, 2, 3, 4, 5, 6, 7, 8].flatMap((k) => [40 * k, -40 * k])];
interface Disc { x: number; y: number; r: number; id: string }
function clearance(a: MapNode, b: MapNode, bend: number, discs: Disc[]): number {
  const pts = [...Array(33)].map((_, i) => bentPoint(a, b, bend, i / 32));
  let worst = Infinity;
  for (const m of discs) {
    if (m.id === a.id || m.id === b.id) continue;
    for (let i = 1; i < pts.length; i++) {
      const p = pts[i - 1], q = pts[i], dx = q.x - p.x, dy = q.y - p.y;
      const t = Math.max(0, Math.min(1, ((m.x - p.x) * dx + (m.y - p.y) * dy) / (dx * dx + dy * dy || 1)));
      worst = Math.min(worst, Math.hypot(p.x + t * dx - m.x, p.y + t * dy - m.y) - m.r);
    }
  }
  return worst;
}
function bendOf(a: MapNode, b: MapNode, solid: Disc[], labels: Disc[]): number {
  const all = [...solid, ...labels];
  let best = 0, room = -Infinity, spared: number | null = null;
  for (const bend of BENDS) {
    if (clearance(a, b, bend, all) >= 4) return bend;
    const c = clearance(a, b, bend, solid);
    if (c >= 4 && spared === null) spared = bend;
    if (c > room) { room = c; best = bend; }
  }
  return spared ?? best;
}

export const DOT_R = { agent: 18, procedure: 6 };
export const LINE_H = 15;
const LABEL = 120, TOP = 96, STEP = 36, ROW_GAP = 84, FAN = 104, EDGE = 4, MIN_HEIGHT = 560, RIGHT_FRAC = 0.83, RX_MAX = 112;
const HUB_MAX = 168, HUB_MIN = 36, HUB_ATTACH = 12, BOLD = 1.12, SIDE_GAP = DOT_R.agent + 11, HUB_ABOVE = SIDE_GAP, HUB_BELOW = DOT_R.agent + 20;

const HANGUL = /[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]/;
export const textWidth = (s: string, bold = false): number =>
  [...s].reduce((w, ch) => w + (HANGUL.test(ch) ? 14 : 7.4), 0) * (bold ? BOLD : 1);

export function wrapLabel(label: string, maxPx: number, maxLines = 2): string[] {
  const lines: string[] = [];
  let cur = "";
  const push = () => { if (cur) lines.push(cur); cur = ""; };
  for (const word of label.split(/\s+/).filter(Boolean)) {
    const joined = cur ? `${cur} ${word}` : word;
    if (textWidth(joined) <= maxPx) { cur = joined; continue; }
    push();
    if (textWidth(word) <= maxPx) { cur = word; continue; }
    for (const ch of word) { if (textWidth(cur + ch) > maxPx) push(); cur += ch; }
  }
  push();
  if (lines.length > maxLines) {
    let last = lines.slice(maxLines - 1).join(" ");
    while (textWidth(`${last}…`) > maxPx && last.length > 1) last = last.slice(0, -1);
    lines.length = maxLines - 1;
    lines.push(`${last}…`);
  }
  return lines;
}

export function fitLabel(label: string, maxPx: number, bold = false): string {
  if (textWidth(label, bold) <= maxPx) return label;
  const kept = [...label];
  while (kept.length > 1 && textWidth(`${kept.join("")}…`, bold) > maxPx) kept.pop();
  return `${kept.join("").trimEnd()}…`;
}

const bandOf = (t: MapText): [number, number] => [t.y - 11, t.y + (t.lines.length - 1) * LINE_H + 4];
function textBox(t: MapText, bold: boolean): Rect {
  const w = Math.max(0, ...t.lines.map((s) => textWidth(s, bold)));
  const x0 = t.anchor === "start" ? t.x : t.anchor === "end" ? t.x - w : t.x - w / 2;
  const [y0, y1] = bandOf(t);
  return { x0, x1: x0 + w, y0, y1 };
}
export const labelBox = (n: MapNode): Rect => textBox(n.text, n.kind === "agent");

const around = (x: number, y: number, m: number): Rect => ({ x0: x - m, x1: x + m, y0: y - m, y1: y + m });
const grown = (r: Rect, m: number): Rect => ({ x0: r.x0 - m, x1: r.x1 + m, y0: r.y0 - m, y1: r.y1 + m });
const lineRects = (a: MapNode, b: MapNode, bend: number): Rect[] => {
  const steps = Math.max(2, Math.ceil(Math.hypot(b.x - a.x, b.y - a.y) / 4));
  return [...Array(steps + 1)].map((_, i) => bentPoint(a, b, bend, i / steps)).map((p) => around(p.x, p.y, 4));
};

type Span = [number, number];
function gapsIn(y0: number, y1: number, obstacles: Rect[], lo: number, hi: number): Span[] {
  const spans = obstacles.filter((o) => o.y0 < y1 && o.y1 > y0).map((o): Span => [o.x0, o.x1]).sort((p, q) => p[0] - q[0]);
  const out: Span[] = [];
  let cursor = lo;
  for (const [x0, x1] of spans) {
    if (x0 > cursor) out.push([cursor, Math.min(x0, hi)]);
    cursor = Math.max(cursor, x1);
    if (cursor >= hi) break;
  }
  if (cursor < hi) out.push([cursor, hi]);
  return out.filter(([p, q]) => q > p);
}

function slide(center: number, want: number, gaps: Span[]): { x0: number; w: number } | null {
  let best: { x0: number; w: number; off: number } | null = null;
  for (const [g0, g1] of gaps) {
    const w = Math.min(want, g1 - g0), x0 = Math.max(g0, Math.min(center - w / 2, g1 - w));
    if (x0 > center + HUB_ATTACH || x0 + w < center - HUB_ATTACH) continue;
    const off = Math.abs(x0 + w / 2 - center);
    if (!best || w > best.w + 0.5 || (Math.abs(w - best.w) <= 0.5 && off < best.off)) best = { x0, w, off };
  }
  return best;
}

function procedureText(x: number, y: number, right: boolean, title: string, width: number): MapText {
  const edge = DOT_R.procedure + 7;
  const avail = right ? width - x - edge - EDGE : x - edge - EDGE;
  const lines = wrapLabel(title, Math.max(60, Math.min(LABEL + 40, avail)));
  return { x: round(right ? x + edge : x - edge), y: round(y + 4 - (lines.length - 1) * LINE_H / 2), anchor: right ? "start" : "end", lines };
}

const columnsAt = (width: number) => [Math.max(LABEL + 80, width * 0.38), Math.min(width - LABEL - 62, width * RIGHT_FRAC)];
export function narrowAt(width: number): boolean { const [l, r] = columnsAt(width); return r - l < LABEL + 8; }

const countOf = (procedures: MapProcedure[], id: string) => procedures.filter((p) => p.agent === id).length;
const hubOf = (agents: MapAgent[], procedures: MapProcedure[]): MapAgent | null =>
  agents.filter((a) => a.tier === "verify")
    .sort((a, b) => countOf(procedures, b.id) - countOf(procedures, a.id) || a.id.localeCompare(b.id))[0] || null;
const gridOf = (agents: MapAgent[], hub: MapAgent | null) => agents.filter((a) => a.id !== hub?.id)
  .sort((a, b) => (a.tier === "verify" ? 1 : 0) - (b.tier === "verify" ? 1 : 0) || a.id.localeCompare(b.id));

interface Stack { rows: MapAgent[][]; cys: number[]; hub: MapAgent | null; hubY: number; height: number }

function stackOf(agents: MapAgent[], procedures: MapProcedure[], narrow = false): Stack {
  const ranked = hubOf(agents, procedures), grid = gridOf(agents, ranked);
  const hub = narrow ? null : ranked, per = narrow ? 1 : 2;
  if (narrow && ranked) grid.push(ranked);
  const rows: MapAgent[][] = [];
  for (let i = 0; i < grid.length; i += per) rows.push(grid.slice(i, i + per));
  const ext = (row: MapAgent[]) => Math.max(0, ...row.map((a) => Math.max(0, countOf(procedures, a.id) - 1) * STEP / 2));
  const cys: number[] = [];
  let below = 0;
  rows.forEach((row, r) => {
    const e = ext(row), cy = r === 0 ? TOP + e : below + ROW_GAP + e;
    cys.push(cy);
    below = cy + Math.max(e, 38);
  });
  if (!hub) return { rows, cys, hub, hubY: 0, height: below + ROW_GAP };
  const hubY = rows.length ? below + ROW_GAP : TOP;
  return { rows, cys, hub, hubY, height: hubY + Math.max(Math.max(0, countOf(procedures, hub.id) - 1) * STEP, 38) + ROW_GAP };
}

export const FOLD_AT = 8;
export const foldsAt = (agents: { id: string }[]): boolean => agents.length > FOLD_AT;
const CELL_W = 168, CELL_TOP = 40, CELL_GAP = 26, NAME_LINES = 4, P_STEP = 30, P_TOP = 22;

interface Grid { cols: number; cellW: number; cells: { a: MapAgent; x: number; y: number; lines: string[]; open: boolean }[]; height: number }

function gridLayout(agents: MapAgent[], procedures: MapProcedure[], width: number, open: string | null, relations: MapRelation[] = []): Grid {
  const ranked = hubOf(agents, procedures), order = gridOf(agents, ranked);
  if (ranked) order.unshift(ranked);
  const cols = Math.max(2, Math.floor((width - 2 * EDGE) / CELL_W)), cellW = (width - 2 * EDGE) / cols;
  const degree = (id: string) => relations.filter((r) => r.from !== r.to && (r.from === id || r.to === id)).length;
  const most = [...order].sort((a, b) => degree(b.id) - degree(a.id))[0];
  if (most && degree(most.id) >= SOFT_AT) { order.splice(order.indexOf(most), 1); order.splice(Math.min(order.length, Math.floor((cols - 1) / 2)), 0, most); }
  const cells: Grid["cells"] = [];
  let y = CELL_TOP + DOT_R.agent, height = 0;
  for (let i = 0; i < order.length; i += cols) {
    const row = order.slice(i, i + cols).map((a, k) => ({ a, x: EDGE + cellW * (k + 0.5), lines: wrapLabel(a.title, cellW - 16, NAME_LINES), open: a.id === open }));
    const text = Math.max(...row.map((c) => c.lines.length)) * LINE_H;
    const extra = Math.max(0, ...row.map((c) => c.open ? P_TOP + countOf(procedures, c.a.id) * P_STEP : 0));
    for (const c of row) cells.push({ ...c, y });
    height = y + DOT_R.agent + 14 + text + extra;
    y = height + CELL_GAP + DOT_R.agent;
  }
  return { cols, cellW, cells, height: height + CELL_GAP };
}

function foldedMap(agents: MapAgent[], procedures: MapProcedure[], width: number, relations: MapRelation[], open: string | null): { nodes: MapNode[]; links: MapLink[] } {
  const g = gridLayout(agents, procedures, width, open, relations), nodes: MapNode[] = [], links: MapLink[] = [];
  for (const c of g.cells) {
    const ty = c.y + DOT_R.agent + 16;
    nodes.push({ id: c.a.id, kind: "agent", x: round(c.x), y: round(c.y), r: 24, label: c.a.title, anchor: "middle",
                 text: { x: round(c.x), y: round(ty), anchor: "middle", lines: c.lines } });
    if (!c.open) continue;
    const x0 = c.x - g.cellW / 2 + 14, top = ty + (c.lines.length - 1) * LINE_H + P_TOP;
    procedures.filter((p) => p.agent === c.a.id).forEach((p, k) => {
      const y = round(top + k * P_STEP), x = round(x0);
      const lines = wrapLabel(p.title, g.cellW - 40, 2);
      nodes.push({ id: p.id, kind: "procedure", x, y, r: 12, label: p.title, anchor: "start",
                   text: { x: round(x + DOT_R.procedure + 7), y: round(y + 4 - (lines.length - 1) * LINE_H / 2), anchor: "start", lines } });
      links.push({ from: p.id, to: c.a.id, type: "RELATED_TO" });
      for (const pol of p.policies) links.push({ from: pol, to: p.id, type: "ABOUT" });
    });
  }
  const at = new Map(nodes.map((n) => [n.id, n]));
  const degree = new Map<string, number>();
  const rel = relations.filter((r) => r.from !== r.to && at.get(r.from)?.kind === "agent" && at.get(r.to)?.kind === "agent");
  for (const r of rel) for (const id of [r.from, r.to]) degree.set(id, (degree.get(id) || 0) + 1);
  for (const r of rel) {
    const a = at.get(r.from)!, b = at.get(r.to)!, da = degree.get(r.from) || 0, db = degree.get(r.to) || 0;
    if (Math.max(da, db) < SOFT_AT) { links.push({ from: r.from, to: r.to, type: r.type }); continue; }
    const hub = da >= db ? a : b, other = hub === a ? b : a, side = other.x < hub.x - 1 ? -1 : 1;
    const x = round(Math.max(EDGE, Math.min(width - EDGE, hub.x + side * g.cellW / 2)));
    links.push({ from: r.from, to: r.to, type: r.type, soft: true, via: { x, y: round(other.y) } });
  }
  return { nodes, links };
}
export const SOFT_AT = 4;

export function mapHeight(procedures: MapProcedure[], agents: MapAgent[], width = 760, open: string | null = null, relations: MapRelation[] = []): number {
  if (foldsAt(agents)) return gridLayout(agents, procedures, width, open, relations).height;
  return agents.length ? Math.max(MIN_HEIGHT, stackOf(agents, procedures, narrowAt(width)).height) : MIN_HEIGHT;
}

type Side = "left" | "right" | "below" | "column";
interface Place { x: number; y: number; side: Side; pair: boolean }

export function layoutMap(agents: MapAgent[], procedures: MapProcedure[], policies: MapPolicy[],
                          width = 760, height = mapHeight(procedures, agents, width), relations: MapRelation[] = [], open: string | null = null): { nodes: MapNode[]; links: MapLink[] } {
  if (foldsAt(agents)) return foldedMap(agents, procedures, width, relations, open);
  const nodes: MapNode[] = [];
  const links: MapLink[] = [];
  const narrow = narrowAt(width);
  const [leftX, rightX] = columnsAt(width), midX = (leftX + rightX) / 2;
  const fan = Math.max(40, Math.min(FAN, (width - 2 * EDGE - LABEL) / 2)), half = Math.min(LABEL / 2, fan - 18);
  const columnCap = Math.max(HUB_MIN, Math.min(HUB_MAX, width - fan - 120));
  const labelRoom = Math.max(0, ...agents.map((a) => Math.min(textWidth(a.title, true), columnCap))) + SIDE_GAP + EDGE + 1;
  const colX = Math.max(half + EDGE, labelRoom, (width - (half + fan + 18 + LABEL)) / 2 + half);
  const place = new Map<string, Place>();
  const st = stackOf(agents, procedures, narrow), shift = Math.max(0, (height - st.height) / 2);
  st.rows.forEach((row, r) => row.forEach((a, k) => place.set(a.id, narrow ? { x: colX, y: st.cys[r] + shift, side: "column", pair: false }
    : row.length === 1 ? { x: midX, y: st.cys[r] + shift, side: "left", pair: false }
    : { x: k === 0 ? leftX : rightX, y: st.cys[r] + shift, side: k === 0 ? "left" : "right", pair: true })));
  if (st.hub) place.set(st.hub.id, { x: midX, y: st.hubY + shift, side: "below", pair: false });
  const order = [...st.rows.flat(), ...(st.hub ? [st.hub] : [])];
  order.forEach((a) => {
    const c = place.get(a.id)!;
    nodes.push({ id: a.id, kind: "agent", x: round(c.x), y: round(c.y), r: 24, label: a.title, anchor: "middle",
                 text: { x: round(c.x), y: round(c.y), anchor: "middle", lines: [a.title] } });
  });
  order.forEach((a) => {
    const mine = procedures.filter((p) => p.agent === a.id);
    const c = place.get(a.id)!, cx = round(c.x), cy = c.y;
    const right = c.side !== "left";
    const rx = right ? Math.max(40, Math.min(RX_MAX, width - cx - LABEL - 20)) : Math.max(40, Math.min(cx - LABEL - 20, width * 0.24));
    const span = Math.max(1, mine.length - 1) * STEP;
    const top = cy - span / 2;
    mine.forEach((p, k) => {
      let x: number, y: number;
      if (c.side === "below") { x = cx + rx; y = cy + k * STEP; }
      else if (c.side === "column") { x = cx + fan; y = top + k * STEP; }
      else {
        y = mine.length === 1 ? cy : top + k * STEP;
        const ry = Math.max(span / 2 + 30, 60);
        const dx = rx * Math.sqrt(Math.max(0, 1 - ((y - cy) / ry) ** 2));
        x = right ? cx + dx : cx - dx;
      }
      nodes.push({ id: p.id, kind: "procedure", x: round(x), y: round(y), r: 12, label: p.title, anchor: right ? "start" : "end",
                   text: procedureText(round(x), round(y), right, p.title, width) });
      links.push({ from: p.id, to: a.id, type: "RELATED_TO" });
      for (const pol of p.policies) links.push({ from: pol, to: p.id, type: "ABOUT" });
    });
  });
  policies.forEach((pol, i) => {
    const slot = width / (policies.length + 1);
    const x = round(Math.max(110, Math.min(width - 110, slot * (i + 1) * (policies.length === 1 ? 0.75 : 1))));
    nodes.push({ id: pol.id, kind: "policy", x, y: 30, r: 16, label: pol.title, anchor: "middle", text: { x, y: 30, anchor: "middle", lines: [pol.title] } });
  });
  const at = new Map(nodes.map((n) => [n.id, n]));
  const drawn = nodes.filter((n) => n.kind !== "policy");
  const agentNodes = nodes.filter((n) => n.kind === "agent");
  const fanRects = links.filter((l) => l.type === "RELATED_TO").flatMap((l) => lineRects(at.get(l.from)!, at.get(l.to)!, 0));
  const fixed = [...drawn.map((n) => around(n.x, n.y, DOT_R[n.kind as "agent" | "procedure"] + 3)),
                 ...drawn.filter((n) => n.kind === "procedure").map((n) => grown(labelBox(n), 2)), ...fanRects];
  const placeLabels = (extra: Rect[]) => {
    const taken = [...fixed, ...extra];
    for (const n of agentNodes) {
      const c = place.get(n.id)!, column = c.side === "column";
      const cap = column ? columnCap : c.pair ? Math.min(HUB_MAX, rightX - leftX - 12) : HUB_MAX;
      const want = Math.min(cap, textWidth(n.label, true));
      if (column) {
        const x = n.x - SIDE_GAP, y = n.y + 5;
        const gap = gapsIn(y - 11, y + 4, taken, EDGE, x).find(([, q]) => q >= x - 0.5);
        n.text = { x: round(x), y: round(y), anchor: "end", lines: [fitLabel(n.label, Math.max(HUB_MIN, Math.min(cap, gap ? gap[1] - gap[0] : 0)), true)] };
      } else {
        const above = c.side !== "below";
        const ys = above ? [n.y - HUB_ABOVE, n.y + HUB_BELOW] : [n.y + HUB_BELOW, n.y - HUB_ABOVE];
        let best: { y: number; gaps: Span[]; w: number } | null = null;
        for (const y of ys) {
          const gaps = gapsIn(y - 11, y + 4, taken, EDGE, width - EDGE), fit = slide(n.x, want, gaps);
          if (fit && (!best || fit.w > best.w + 0.5)) best = { y, gaps, w: fit.w };
          if (fit && fit.w >= want - 0.5) break;
        }
        const y = best?.y ?? ys[0], text = fitLabel(n.label, Math.max(HUB_MIN, best?.w ?? 0), true), w = textWidth(text, true);
        const fit = best && slide(n.x, w, best.gaps), x0 = fit ? fit.x0 : n.x - w / 2;
        n.text = Math.abs(x0 + w / 2 - n.x) < 0.5 ? { x: n.x, y: round(y), anchor: "middle", lines: [text] } : { x: round(x0), y: round(y), anchor: "start", lines: [text] };
      }
      taken.push(grown(labelBox(n), 2));
    }
  };
  placeLabels([]);
  const labelDiscs = agentNodes.flatMap((n) => {
    const b = labelBox(n), cy = (b.y0 + b.y1) / 2, count = Math.max(1, Math.ceil((b.x1 - b.x0) / 12));
    return [...Array(count)].map((_, i) => ({ x: b.x0 + (i + 0.5) * (b.x1 - b.x0) / count, y: cy, r: 9, id: "" }));
  });
  const solid: Disc[] = drawn.map((n) => ({ x: n.x, y: n.y, r: n.r, id: n.id }));
  const roles = new Set(order.map((a) => a.id));
  const related: Rect[] = [];
  for (const r of relations) if (r.from !== r.to && roles.has(r.from) && roles.has(r.to)) {
    const from = at.get(r.from)!, to = at.get(r.to)!, bend = bendOf(from, to, solid, labelDiscs);
    links.push({ from: r.from, to: r.to, type: r.type, bend });
    related.push(...lineRects(from, to, bend));
  }
  if (related.length) placeLabels(related);
  const known = new Set(nodes.map((n) => n.id));
  return { nodes, links: links.filter((l) => known.has(l.from) && known.has(l.to)) };
}

const round = (v: number) => Math.round(v * 10) / 10;

export function policySlug(id: string): string { return withoutPrefix(id, POLICY_ID_PREFIX); }
export function idSlugOf(title: string): string {
  return title.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48).replace(/-+$/, "");
}

export interface AgentOverlap {
  peerId: string;
  peerTitle: string;
  sameProfile: boolean;
  sharedProcedures: number;
  totalProcedures: number;
}

const denyKeyOf = (p: Props): string =>
  JSON.stringify([...new Set(listsOf(p).capability.map((s) => s.trim()).filter(Boolean))].sort());

export function agentOverlaps(agents: ReadAgent[], procedures: ReadProcedure[]): Map<string, AgentOverlap[]> {
  const out = new Map<string, AgentOverlap[]>();
  const procsByAgent = new Map<string, Set<string>>();
  for (const a of agents) procsByAgent.set(a.id, new Set());
  for (const p of procedures) {
    const s = procsByAgent.get(p.agent);
    if (s) s.add(p.id);
  }
  const profileOf = (a: ReadAgent) => ({
    tier: (a.tier || String(a.props?.tier || "")).trim(),
    rung: String(a.props?.rung || "").trim(),
    deny: denyKeyOf(a.props || {}),
  });
  const profiles = new Map(agents.map((a) => [a.id, profileOf(a)]));
  for (const a of agents) {
    const pa = profiles.get(a.id)!, aProcs = procsByAgent.get(a.id)!;
    const hits: AgentOverlap[] = [];
    for (const b of agents) {
      if (a.id === b.id) continue;
      const pb = profiles.get(b.id)!, bProcs = procsByAgent.get(b.id)!;
      const sameProfile = Boolean(pa.tier && pa.rung && pb.tier && pb.rung
        && pa.tier === pb.tier && pa.rung === pb.rung && pa.deny === pb.deny);
      let shared = 0;
      for (const pid of aProcs) if (bProcs.has(pid)) shared++;
      const procOverlap = aProcs.size >= 1 && shared / aProcs.size >= 0.5;
      if (sameProfile || procOverlap) {
        hits.push({ peerId: b.id, peerTitle: b.title, sameProfile, sharedProcedures: shared, totalProcedures: aProcs.size });
      }
    }
    if (hits.length) out.set(a.id, hits);
  }
  return out;
}

const parseDayMs = (s?: string): number | null => {
  if (!s) return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s.trim());
  if (!m) return null;
  const ms = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Number.isNaN(ms) ? null : ms;
};

export function isUnusedRole(agent: { createdAt?: string; recentRuns30d?: number | null }, today: string, minAgeDays = 14): boolean {
  if (agent.recentRuns30d !== 0) return false;
  const created = parseDayMs(agent.createdAt), now = parseDayMs(today);
  if (created === null || now === null) return false;
  return (now - created) >= minAgeDays * 86_400_000;
}
