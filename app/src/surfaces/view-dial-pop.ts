import { COPY } from "../copy";
import { esc } from "../components";
import { topicJewels } from "../theme";
import { topicTintPlan } from "../topic-tint-table";
import { topicRing } from "../view-tint";
import { kindMark } from "./view-compass-shapes";
import { popVertical } from "./view-compass-pop";
import { whenOf, type Range } from "./view-dial-time";

export interface PopNode { id: string; k: string; d: string; ct?: string; vf?: string; ts?: string }
export type Theme = "light" | "dark";
export const KINDS = ["concept", "doc", "decision", "record", "episode", "bridge", "entity"] as const;
export const kindOf = (n: Pick<PopNode, "k">): string => (n.k === "decision" || n.k === "record" || n.k === "episode" || n.k === "bridge" || n.k === "doc" || n.k === "entity" ? n.k : "concept");
const tKind = (n: PopNode) => (n.k === "decision" || n.k === "record" || n.k === "episode" ? n.k : "concept");
export const when = (n: PopNode): string => whenOf(n, "valid");

export function allDaysOf(nodes: readonly PopNode[]): string[] {
  const ds = nodes.map(when).filter(Boolean).sort(), before = COPY.ui.compass.before;
  if (!ds.length) return [before];
  const lo = ds[Math.floor(ds.length * .005)], out = [before];
  for (let x = Date.parse(lo); x <= Date.parse(ds[ds.length - 1]); x += 864e5) out.push(new Date(x).toISOString().slice(0, 10));
  return out;
}
export const dayIndex = (days: readonly string[]) => { const m = new Map(days.map((d, i) => [d, i])); return (d: string) => m.get(d) ?? (d && d < days[1] ? 0 : undefined); };
export const outOfRange = (n: PopNode, sel: Range): boolean => { const w = n.k === "topic" ? "" : when(n); return !!sel && !!w && (w < sel[0] || w > sel[1]); };

const mark = (k: string) => k === "topic" || k === "bridge"
  ? `<svg class="cmp-mk" viewBox="-8 -8 16 16" aria-hidden="true">${k === "topic" ? topicRing(6, "currentColor", 1.8) : `<path d="M-4.2 -4.2A6 6 0 0 1 4.2 -4.2M4.2 4.2A6 6 0 0 1 -4.2 4.2" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/><circle r="2" fill="currentColor"/>`}</svg>`
  : kindMark(k);

export function kindsHTML(nodes: readonly PopNode[], koff: readonly string[], tsel: Range): string {
  const KIND: Record<string, string> = COPY.ui.compass.kinds, c: Record<string, number> = {};
  let inRangeCount = 0;
  for (const n of nodes) {
    if (tsel && (!when(n) || when(n) < tsel[0] || when(n) > tsel[1])) continue;
    const k = kindOf(n);
    c[k] = (c[k] || 0) + 1;
    if (!koff.includes(k)) inRangeCount++;
  }
  const kinds = KINDS.map((k) => `<button class="cmp-lk${koff.includes(k) ? " off" : ""}" type="button" data-cmp-k="${k}" aria-pressed="${!koff.includes(k)}">${mark(k)}<span>${KIND[k]}</span><em>${c[k] || 0}</em></button>`).join("");
  const head = `<div class="cmp-pop-head"><span class="cmp-sec-h">${esc(COPY.ui.dial.filterTotal(inRangeCount, nodes.length))}</span>${koff.length ? `<button class="btn btn-sm" type="button" data-cmp-reset>${esc(COPY.ui.dial.filterClearAll)}</button>` : ""}</div>`;
  return `${head}<div class="cmp-kinds">${kinds}</div>`;
}

export function filterPopHTML(nodes: readonly PopNode[], koff: readonly string[], tsel: Range): string {
  return `<div class="cmp-sec">${kindsHTML(nodes, koff, tsel)}</div>`;
}

export function legendHTML(domains: Iterable<string>, theme: Theme): string {
  const C = COPY.ui.compass, KIND: Record<string, string> = C.kinds;
  const plan = topicTintPlan(theme), mine = new Set([...domains].map((t) => plan.areaOf.get(t)));
  const areas = [...plan.areas].filter(([a]) => mine.has(a)).map(([a, col]) => `<span class="cmp-sw"><i style="background:${col}"></i>${a.split("/").pop()}</span>`).join("");
  const row = (art: string, name: string) => `<div class="cmp-lr"><svg viewBox="0 0 44 16" aria-hidden="true">${art}</svg><span>${name}</span></div>`;
  return `${row(mark("topic").replace('class="cmp-mk"', 'x="14" width="16"'), esc(KIND.topic))}
      ${row(`<path d="M2 6.6L42 7.6L42 8.4L2 9.4Z" fill="currentColor"/>`, esc(C.legendRows.meaning))}
      ${row(`<path d="M2 7.4H42" stroke="currentColor" stroke-width="1.4"/><path d="M19 4L23 8L19 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>`, esc(C.legendRows.order))}
      ${row(`<path d="M4 2V10Q4 14 8 14H40" fill="none" stroke="currentColor" stroke-width="2"/>`, esc(C.legendRows.attached))}
      ${row(`<circle cx="22" cy="8" r="5" fill="currentColor"/><path d="M15.6 4.2A6.4 6.4 0 0 0 15.6 11.8" fill="none" stroke="currentColor" stroke-width="2"/>`, esc(C.legendRows.otherTopic))}
      ${row(`<path d="M17.8 3.8A6 6 0 0 1 26.2 3.8M26.2 12.2A6 6 0 0 1 17.8 12.2" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/><circle cx="22" cy="8" r="2" fill="currentColor"/>`, esc(KIND.bridge))}
      <div class="cmp-sws">${areas}</div>`;
}

export function legendPopHTML(nodes: readonly PopNode[], _koff: readonly string[], _tsel: Range, theme: Theme): string {
  const KIND: Record<string, string> = COPY.ui.compass.kinds;
  const shapes = KINDS.map((k) => `<span class="cmp-lshape">${mark(k)}<span>${esc(KIND[k])}</span></span>`).join("");
  return `<div class="cmp-sec"><div class="cmp-lshapes">${shapes}</div><div class="cmp-legend">${legendHTML(new Set(nodes.map((n) => n.d).filter(Boolean)), theme)}</div></div>`;
}

export type TimePreset = "7" | "30" | "all" | "custom";

export function timeHTML(nodes: readonly PopNode[], days: readonly string[], koff: readonly string[], tsel: Range, theme: Theme, width: number, preset: TimePreset = tsel ? "custom" : "all"): string {
  const C = COPY.ui.compass, KIND: Record<string, string> = C.kinds, dIdx = dayIndex(days);
  const jewel = (i: number) => `#${topicJewels[theme][i].toString(16).padStart(6, "0")}`;
  const K: [string, string, string][] = [["decision", KIND.decision, jewel(3)], ["record", KIND.record, jewel(1)], ["episode", KIND.episode, jewel(0)], ["concept", C.conceptAndDoc, jewel(2)]];
  const ns = nodes.filter((n) => when(n) && !koff.includes(kindOf(n))), W = Math.max(300, Math.round(width - 34)), H = 80, padB = 14, bw = W / days.length;
  const stack = days.map((): Record<string, number> => ({ decision: 0, record: 0, episode: 0, concept: 0 }));
  for (const n of ns) { const i = dIdx(when(n)); if (i != null) stack[i][tKind(n)]++; }
  const tot = stack.map((q) => q.decision + q.record + q.episode + q.concept), maxC = Math.max(1, ...tot), sc = (c: number) => (H - padB - 4) * c / maxC;
  const i0 = tsel ? (dIdx(tsel[0]) ?? 0) : -1, i1 = tsel ? (dIdx(tsel[1]) ?? days.length - 1) : -1; let bars = "";
  days.forEach((d, i) => {
    let y = H - padB; const inR = !tsel || (i >= i0 && i <= i1);
    for (const [k, , c] of K) { const h = sc(stack[i][k]); if (!h) continue; y -= h; bars += `<rect x="${(i * bw).toFixed(1)}" y="${y.toFixed(1)}" width="${Math.max(1, bw - .4).toFixed(1)}" height="${h.toFixed(1)}" style="fill:${c};opacity:${inR ? .9 : .22}"/>`; }
    if (i === 0) bars += `<text x="0" y="${H - 2}">${esc(C.before)}</text>`; else if (d.endsWith("-01") && i * bw > 22) bars += `<text x="${(i * bw + 1).toFixed(1)}" y="${H - 2}">${d.slice(5)}</text>`;
  });
  if (tsel) bars += `<rect class="sel" x="${(i0 * bw).toFixed(1)}" y="1" width="${((i1 - i0 + 1) * bw).toFixed(1)}" height="${H - padB - 1}" rx="3"/>`;
  const rows = ns.filter((n) => !tsel || (when(n) >= tsel[0] && when(n) <= tsel[1]));
  const undated = nodes.filter((n) => !when(n)).length, noDays = days.length < 2;
  const lab = noDays ? esc(C.noDates) : tsel ? `${tsel[0] === "0000-01-01" ? C.start : tsel[0]} ~ ${tsel[1]}` : `${days[1]} ~ ${days[days.length - 1]}`;
  return `      <div class="cmp-seg">${[["7", C.days(7)], ["30", C.days(30)], ["all", C.all]].map(([k, l]) => `<button class="btn btn-sm${preset === k ? " on" : ""}" type="button" data-cmp-r="${k}" aria-pressed="${preset === k}"${noDays && k !== "all" ? " disabled" : ""}>${l}</button>`).join("")}</div>
      <p class="cmp-range">${lab}</p>
      <div class="cmp-tleg">${K.map(([k, name, c]) => `<span><i style="background:${c}"></i>${name} ${rows.filter((n) => tKind(n) === k).length}</span>`).join("")}${undated ? `<span title="${esc(C.undatedTip)}">${esc(C.undated(undated))}</span>` : ""}</div>
      ${noDays ? "" : `<svg class="cmp-bars" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" data-bars>${bars}</svg>`}`;
}

export function placePop(pop: HTMLElement, btn: Element | null): void {
  if (!btn) return; const r = btn.getBoundingClientRect();
  const card = (document.querySelector("#surface") || document.body).getBoundingClientRect(), gap = 8;
  pop.style.maxWidth = "none"; pop.style.left = "0px"; pop.style.right = "auto";
  const want = pop.offsetWidth || 0, room = r.right - card.left - gap, vw = window.innerWidth;
  if (want <= room) { pop.style.left = "auto"; pop.style.right = `${Math.round(vw - r.right)}px`; pop.style.maxWidth = `${Math.max(0, Math.round(room))}px`; }
  else { const w = Math.min(want, vw - gap * 2); pop.style.left = `${Math.round(Math.max(gap, Math.min(card.left + gap, vw - gap - w)))}px`; pop.style.maxWidth = `${Math.round(w)}px`; }
  pop.style.maxHeight = "none"; const v = popVertical({ btnTop: r.top, btnBottom: r.bottom, areaTop: card.top, areaBottom: card.bottom, need: pop.scrollHeight || 0, gap });
  if (v.up) { pop.style.top = "auto"; pop.style.bottom = `${Math.round(window.innerHeight - v.edge)}px`; } else { pop.style.bottom = "auto"; pop.style.top = `${v.edge}px`; }
  pop.style.maxHeight = `min(80dvh, 46rem, ${v.max}px)`;
}

export const barDay = (e: PointerEvent, bars: Element, n: number): number => { const r = bars.getBoundingClientRect(); return Math.max(0, Math.min(n - 1, Math.floor((e.clientX - r.left) / (r.width / n)))); };
