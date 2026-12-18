import { COPY } from "./copy";
import { esc } from "./components";
import { vocabularyOptions } from "./gate-vocabulary";

export type GateArg = { name: string; shape: "text" | "number" | "choice" | "repos" | "actions" | "rules"; pattern?: string; max?: number; choices?: string[] };
export type GateKind = { type: string; required: "block" | "interrupt" | null; args: GateArg[] };
const ID_RE = /^[a-z][a-z0-9_]{0,63}$/;

type Check = { type: string; [arg: string]: unknown };
type Row = { id: string; check: Check; on_fail: "block" | "interrupt"; orig?: unknown };

export function gateKindsOf(read: unknown): GateKind[] {
  const list = read && typeof read === "object" ? (read as { gate_kinds?: unknown }).gate_kinds : undefined;
  return Array.isArray(list) ? list.filter((k): k is GateKind => !!k && typeof k.type === "string" && Array.isArray(k.args)) : [];
}

const fixId = (id: string): string => { const s = id.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^[^a-z]+/, "").slice(0, 64); return s || "check"; };
const label = (name: string): string => (COPY.ui.procedure.gate.args as Record<string, string>)[name] ?? name;
const argErrors = (a: GateArg, v: unknown): string[] => {
  const G = COPY.ui.procedure.gate;
  if (a.shape === "repos" || a.shape === "actions" || a.shape === "rules") return Array.isArray(v) && v.length ? [] : [G.errChoose(label(a.name))];
  if (a.shape === "number") return typeof v === "number" && Number.isFinite(v) ? [] : [G.errFill(label(a.name))];
  if (a.shape === "choice") return typeof v === "string" && (a.choices || []).includes(v) ? [] : [G.errChoose(label(a.name))];
  const t = typeof v === "string" ? v.trim() : "";
  if (!t) return [G.errFill(label(a.name))];
  return (a.pattern && !new RegExp(a.pattern).test(t)) || (a.max && t.length > a.max) ? [G.errForm(label(a.name))] : [];
};
const blank = (k: GateKind | undefined, first: string[]): Check => ({ type: k?.type || "",
  ...Object.fromEntries((k?.args || []).map((a) => [a.name, a.shape === "repos" ? [...first] : a.shape === "actions" || a.shape === "rules" ? []
    : a.shape === "choice" ? (a.choices || [])[0] ?? "" : a.shape === "number" ? null : ""])) });
const clean = (c: Check, k: GateKind | undefined): Check => ({ type: c.type,
  ...Object.fromEntries((k?.args || []).map((a) => { const v = c[a.name];
    return [a.name, Array.isArray(v) ? [...v] : typeof v === "string" && a.shape === "text" ? v.trim() : v]; })) });

export interface GateEditor { get(): { value: unknown; errors: string[] } }

export function declaredRepos(props: Record<string, unknown> | null | undefined): string[] {
  const out: string[] = [];
  const add = (x: unknown) => { if (typeof x === "string" && x.trim() && !out.includes(x.trim())) out.push(x.trim()); };
  if (Array.isArray(props?.repos)) props.repos.forEach(add);
  if (Array.isArray(props?.surfaces)) for (const s of props.surfaces as Array<Record<string, unknown>>) if (s && s.kind === "repository") add(s.name);
  return out;
}

export function mountGateEditor(host: HTMLElement, opts: { kind: "gates" | "checks"; value: unknown; readOnly: boolean; onChange: () => void; repos?: string[]; vocabulary?: unknown[]; kinds?: GateKind[] }): GateEditor {
  const { actions: ACTIONS, rules: COPY_RULES } = vocabularyOptions(...(opts.vocabulary ?? []));
  const G = COPY.ui.procedure.gate, isGates = opts.kind === "gates", ro = opts.readOnly;
  const KINDS = new Map((opts.kinds ?? []).map((k) => [k.type, k]));
  const required = (t: string) => isGates ? KINDS.get(t)?.required ?? null : null;
  const src = Array.isArray(opts.value) ? opts.value : [];
  const named = src.flatMap((g: any) => Array.isArray(g?.check?.repos) ? g.check.repos : Array.isArray(g?.repos) ? g.repos : []);
  const GATE_REPOS: string[] = declaredRepos({ repos: [...(opts.repos || []), ...named] });
  const first = (): string[] => GATE_REPOS.length ? [GATE_REPOS[0]] : [];
  const pool = (a: GateArg): readonly string[] => a.shape === "repos" ? GATE_REPOS : a.shape === "actions" ? ACTIONS : a.shape === "rules" ? COPY_RULES : [];
  const checkErrors = (c: Check): string[] => { const k = KINDS.get(c.type); return k ? k.args.flatMap((a) => argErrors(a, c[a.name])) : [G.errType]; };
  const addable = [...KINDS.values()].filter((k) => !required(k.type));
  let rows: Row[] = src.map((g: any, i: number) => isGates
    ? (typeof g === "string" ? { id: `command_${i + 1}`, check: { type: "command_success", command: g, repos: [...GATE_REPOS] }, on_fail: "block" as const, orig: g }
      : { id: String(g?.id || `check_${i + 1}`), check: { ...(g?.check || { type: "" }) }, on_fail: g?.on_fail === "interrupt" ? "interrupt" as const : "block" as const, orig: g })
    : { id: "", check: { ...(g || { type: "" }) }, on_fail: "block" as const, orig: g });
  let touched = false;

  const name = (t: string) => (G.types as Record<string, string>)[t] || t;
  const chk = (arg: string, value: string, on: boolean, text: string, i: number) =>
    `<label class="pe-check"><input type="checkbox" data-i="${i}" data-set="${esc(arg)}" value="${esc(value)}"${on ? " checked" : ""}${ro ? " disabled" : ""}><span>${esc(text)}</span></label>`;
  const argHtml = (a: GateArg, c: Check, i: number): string => {
    const v = c[a.name], l = esc(label(a.name)), dis = ro ? " disabled" : "", rdo = ro ? " readonly" : "";
    if (a.shape === "repos" || a.shape === "actions" || a.shape === "rules") {
      const on = Array.isArray(v) ? v : [];
      return `<div class="ge-opts">${a.shape === "repos" ? `<span class="ge-k">${l}</span>` : ""}${pool(a).map((x) =>
        chk(a.name, x, on.includes(x), a.shape === "actions" ? (G.actions as Record<string, string>)[x] ?? x : x, i)).join("")}</div>`;
    }
    if (a.shape === "choice") return `<select class="ge-arg" data-i="${i}" data-arg="${esc(a.name)}" aria-label="${l}"${dis}>${(a.choices || []).map((x) =>
      `<option value="${esc(x)}"${x === v ? " selected" : ""}>${esc(x)}</option>`).join("")}</select>`;
    const ph = (G.placeholders as Record<string, string>)[a.name];
    return `<input class="ge-arg" data-i="${i}" data-arg="${esc(a.name)}"${a.shape === "number" ? ` type="number" step="any"` : ""} value="${esc(v == null ? "" : String(v))}"${ph ? ` placeholder="${esc(ph)}"` : ""} aria-label="${l}"${rdo}>`;
  };
  const rowHtml = (r: Row, i: number) => {
    const c = r.check, req = !!required(c.type), k = KINDS.get(c.type);
    const choices = [...addable, ...(k && !addable.includes(k) ? [k] : [])];
    const typeSel = req || ro || !k ? `<span class="ge-type">${esc(name(c.type))}</span>`
      : `<select class="ge-type-pick" data-i="${i}" aria-label="${esc(G.typeLabel)}">${choices
        .map((t) => `<option value="${esc(t.type)}"${t.type === c.type ? " selected" : ""}>${esc(name(t.type))}</option>`).join("")}</select>`;
    const body = (k?.args || []).map((a) => argHtml(a, c, i)).join("");
    const hintText = (G.hints as Record<string, string>)[c.type];
    const hint = hintText ? `<p class="ge-hint">${esc(hintText)}</p>` : "";
    const fail = !isGates ? "" : req || ro ? `<span class="ge-fail">${esc(G.onFail[r.on_fail])}</span>`
      : `<select class="ge-fail-pick" data-i="${i}" aria-label="${esc(G.onFailLabel)}">${(["block", "interrupt"] as const).map((f) =>
        `<option value="${f}"${f === r.on_fail ? " selected" : ""}>${esc(G.onFail[f])}</option>`).join("")}</select>`;
    const badId = isGates && !ID_RE.test(r.id) ? `<p class="ge-warn">${esc(G.badId(r.id, fixId(r.id)))}</p>` : "";
    const errs = checkErrors(c);
    return `<div class="ge-row${req ? " ge-req" : ""}" data-i="${i}"><div class="ge-head">${typeSel}${fail}${req || ro ? (req ? `<span class="ge-lock">${esc(G.required)}</span>` : "")
      : `<button type="button" class="ge-x" data-del="${i}" aria-label="${esc(G.remove)}">✕</button>`}</div>${hint}${body}${badId}${errs.length && touched ? `<p class="ge-err">${esc(errs.join(" "))}</p>` : ""}</div>`;
  };
  const paint = () => {
    host.innerHTML = `<div class="ge-list">${rows.map(rowHtml).join("") || `<p class="hint">${esc(isGates ? G.emptyGates : G.emptyChecks)}</p>`}</div>`
      + (ro || !addable.length ? "" : `<button type="button" class="btn ge-add">+ ${esc(isGates ? G.addGate : G.addCheck)}</button>`);
  };
  paint();
  const changed = (repaint = false) => { touched = true; if (repaint) paint(); opts.onChange(); };
  host.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    if (t.closest(".ge-add")) { const k = addable[0], n = rows.filter((r) => r.check.type === k.type).length + 1;
      rows.push({ id: `${k.type === "command_success" ? "command" : k.type}_${n}`, check: blank(k, first()), on_fail: "block" }); changed(true);
      host.querySelector<HTMLElement>(".ge-row:last-child .ge-arg")?.focus(); return; }
    const del = t.closest<HTMLElement>("[data-del]"); if (del) { rows.splice(Number(del.dataset.del), 1); changed(true); }
  });
  host.addEventListener("change", (e) => {
    const t = e.target as HTMLInputElement | HTMLSelectElement, i = Number(t.dataset.i), r = rows[i]; if (!r) return;
    if (t.classList.contains("ge-type-pick")) { r.check = blank(KINDS.get(t.value), first()); r.orig = undefined;
      if (isGates && !r.id.startsWith(t.value)) r.id = `${t.value}_${i + 1}`; changed(true); return; }
    if (t.classList.contains("ge-fail-pick")) { r.on_fail = t.value as Row["on_fail"]; r.orig = undefined; changed(); return; }
    const arg = KINDS.get(r.check.type)?.args.find((a) => a.name === (t.dataset.set || t.dataset.arg));
    if (arg && t.dataset.set) { const cur = new Set(Array.isArray(r.check[arg.name]) ? r.check[arg.name] as string[] : []);
      (t as HTMLInputElement).checked ? cur.add(t.value) : cur.delete(t.value);
      r.check[arg.name] = pool(arg).filter((x) => cur.has(x)); r.orig = undefined; changed(); return; }
    if (arg && arg.shape === "choice") { r.check[arg.name] = t.value; r.orig = undefined; changed(); }
  });
  host.addEventListener("input", (e) => { const t = e.target as HTMLInputElement; if (!t.classList.contains("ge-arg") || t.tagName !== "INPUT") return;
    const r = rows[Number(t.dataset.i)], arg = r && KINDS.get(r.check.type)?.args.find((a) => a.name === t.dataset.arg); if (!r || !arg) return;
    r.check[arg.name] = arg.shape === "number" ? (t.value.trim() === "" ? null : Number(t.value)) : t.value; r.orig = undefined; touched = true; opts.onChange(); });

  return {
    get() {
      if (!touched) return { value: opts.value ?? [], errors: [] };
      const errors = rows.flatMap((r) => checkErrors(r.check));
      if (isGates) {
        const ids = new Set<string>();
        const value = rows.map((r) => { let id = ID_RE.test(r.id) ? r.id : fixId(r.id), k = 2; while (ids.has(id)) id = `${fixId(r.id)}_${k++}`; ids.add(id);
          return { id, check: clean(r.check, KINDS.get(r.check.type)), on_fail: required(r.check.type) || r.on_fail }; });
        return { value, errors };
      }
      return { value: rows.map((r) => clean(r.check, KINDS.get(r.check.type))), errors };
    },
  };
}

export function canon(v: unknown): string {
  const walk = (x: unknown): unknown => Array.isArray(x) ? x.map(walk) : x && typeof x === "object"
    ? Object.fromEntries(Object.keys(x as object).sort().map((k) => [k, walk((x as Record<string, unknown>)[k])])) : x;
  return JSON.stringify(walk(v ?? []));
}
