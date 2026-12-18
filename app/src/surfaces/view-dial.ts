import { COPY } from "../copy";
import { esc } from "../components";
import { icon } from "../icons";
import { toggleChoiceMenu } from "../choice-menu";
import { addTopics, topicTint } from "../topic-tint-table";
import { topicRing } from "../view-tint";
import { isRecent, localDay } from "../view-time-state";
import { NO_TYPE, classTime, dialModel, groupOf, mod, type DialEdge, type DialModel, type DialNode, type GroupKey } from "./view-dial-model";
import { SLOT, applyPending, expandModeOf, focusOf, frame, initialDial, openData, openSide, openWork, refreshDial, setAll, setExpandMode, stepWing, jumpWing, want, workKey, dataKey, type DialState, type ExpandMode } from "./view-dial-wing";
import { followFrom, selectNode, turnTop } from "./view-dial-follow";
import { ended, initialTime, listed, setRange, rangeOf, barStart, barMove, barEnd, type DialTime } from "./view-dial-time";
import { boundaryDrag, inBand, keyMove, nearestZone, pinchZoom, swipeAxis, wheelCanScrollWing, wheelStep, wingDrag, zoneScrollLeft, type Gates, type SwipeAxis } from "./view-dial-input";
import { HOPS, type Hops } from "./view-dial-lines";
import { OPEN_DELAY, seedEntry, seedOf, type Seed } from "./view-dial-seed";
import type { DialNodeIn } from "./view-dial-data";
import { isFresh, readVisit, restoreVisit, revealWork, sinceVisit, visitOf, writeVisit, type Since, type VisitStore } from "./view-dial-visit";
import { briefKey, forceMap, forceOf } from "./view-dial-ontology";
import type { DecisionsInForce, EntityBrief } from "../entity-force";
import { bead, dline, f1, hubArcs, mix, ray, shape, short, type BeadKind, type End, type Seg } from "./view-dial-draw";
import { bridgeEnds, bridgesOf, classId, isWork, neighbours, type Nb } from "./view-dial-scene";
import { KINDS, allDaysOf, barDay, filterPopHTML, kindOf, legendPopHTML, outOfRange, placePop, timeHTML, when, type Theme, type TimePreset } from "./view-dial-pop";
export { dialDataFrom } from "./view-dial-data";

export const ONTOLOGY_DOCS_URL = "https://vincs.io/docs/ontology/";
export const RANGE_DIM = 0.16;
export const VBW = 1520, GX = 390, BX = 680, DX = 1040, SAT_X = 1340;
export interface DialInput { nodes: readonly DialNodeIn[]; edges: readonly DialEdge[] }
export interface DialCtx { store?: string; visitScope?: string | null; onOpen?: (id: string) => void; onSelect?: (id: string) => void; onDeselect?: () => void; onDestroy?: () => void; onFilter?: (visibleIds: Set<string>, totalCount: number) => void; brief?: (id: string, asOf: string) => Promise<EntityBrief | null>; visit?: { space: string; store?: VisitStore; now?: () => number } }
export interface DialHandle { destroy: () => void; side: HTMLElement; detailSlot: HTMLElement; setDetailOpen: (open: boolean) => void; tools: HTMLElement; focus: (id: string | null) => void; has: (id: string) => boolean; titleOf: (id: string) => string; colour: (domain: string) => string; centre: () => string; retheme: () => void }
interface Place { x: number; y: number; r: number; o: number; s: number; vis: boolean; foc?: boolean }
type Zone = "L" | "B" | "D";

const themeMode = (): Theme => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");
const POINT = "var(--c-point)", MUTE = "var(--c-mute)", DANGER = "hsl(var(--destructive))";
export const FAMILY_NONE = "hsl(var(--family-none))";
export const familyVar = (m: DialModel, cls: string): string => {
  if (cls === NO_TYPE) return FAMILY_NONE;
  const i = m.tops.filter((x) => x !== NO_TYPE).indexOf(m.topOf(cls));
  return i < 0 ? FAMILY_NONE : `hsl(var(--family-${(i % 5) + 1}))`;
};
export const seedText = (s: Seed | null): string => {
  const C = COPY.ui.dial; if (!s) return "";
  return s.why === "recent" ? C.seed(s.cross) : s.why === "linked" ? C.seedLinked : s.why === "concept" ? C.seedConcept : C.seedSubclass;
};
export function sinceHTML(s: Since | null): string {
  const C = COPY.ui.dial; if (!s) return "";
  const total = s.fresh.length + s.ended.length;
  return `<button class="btn btn-sm dial-news" type="button" data-news${total === 0 ? ' disabled aria-disabled="true"' : ""} title="${esc(total === 0 ? C.sinceNone : C.sinceTip)}">${esc(C.since(+s.day.slice(5, 7), +s.day.slice(8, 10), s.fresh.length, s.ended.length))}</button>`;
}
export function barHTML(hops: Hops, mode: ExpandMode, infer: boolean, since: Since | null): string {
  const C = COPY.ui.dial;
  return `<span class="dial-bar-start"></span><button class="btn btn-sm dial-hop" type="button" data-hop aria-haspopup="menu" aria-expanded="false" aria-label="${esc(C.hops)}: ${esc(C.hop(hops))}">${esc(C.hop(hops))}<span class="dial-caret" aria-hidden="true">${icon("chevron-left", 14)}</span></button>`
    + `<button class="btn btn-sm${infer ? " on" : ""}" type="button" data-infer aria-pressed="${infer}">${esc(C.inferView)}</button>`
    + `<span class="seg dial-expand" role="radiogroup" aria-label="${esc(C.expandLabel)}">`
    + `<button class="chip${mode === "single" ? " active" : ""}" type="button" role="radio" data-expand="single" aria-checked="${mode === "single"}">${esc(C.expandSingle)}</button>`
    + `<button class="chip${mode === "all" ? " active" : ""}" type="button" role="radio" data-expand="all" aria-checked="${mode === "all"}">${esc(C.expandAll)}</button>`
    + `<button class="chip${mode === "folded" ? " active" : ""}" type="button" role="radio" data-expand="folded" aria-checked="${mode === "folded"}">${esc(C.expandFolded)}</button>`
    + `</span>` + sinceHTML(since) + `<span class="dial-active-filters" data-dial-filters hidden></span>`;
}
export const toolsHTML = (): string => `<button class="cmp-tbtn" type="button" data-pop="time" aria-haspopup="dialog" aria-expanded="false" aria-pressed="false">${esc(COPY.ui.compass.time)}</button><button class="cmp-tbtn" type="button" data-pop="filter" aria-haspopup="dialog" aria-expanded="false" aria-pressed="false">${esc(COPY.ui.compass.filter)}</button><button class="cmp-tbtn" type="button" data-pop="legend" aria-haspopup="dialog" aria-expanded="false">${esc(COPY.ui.compass.legend)}</button>`;

export function mountDial(host: HTMLElement, data: DialInput, ctx: DialCtx = {}): DialHandle {
  const C = COPY.ui.dial;
  const all = data.nodes, raw = new Map(all.map((n) => [n.id, n])), dom = (id: string) => raw.get(id)?.d || "";
  let koff: string[] = [], timePreset: TimePreset = "all";
  const matchesFilter = (n: DialNodeIn, rg: typeof t.tsel) => !koff.includes(kindOf(n)) && (!rg || (!!when(n) && when(n) >= rg[0] && when(n) <= rg[1]));
  const shown = () => {
    if (!t.tsel) return { nodes: all.filter((n) => (n.dl && n.k !== "entity") || !koff.includes(kindOf(n))), edges: data.edges };
    const keep = all.filter((n) => matchesFilter(n, t.tsel));
    const usedTypes = new Set<string>();
    for (const n of keep) if (n.k === "entity") for (const ty of n.ty || []) usedTypes.add(classId(ty));
    let grew = true;
    while (grew) {
      grew = false;
      for (const e of data.edges) if (e[2] === "INHERITS_FROM" && usedTypes.has(e[0]) && !usedTypes.has(e[1])) { usedTypes.add(e[1]); grew = true; }
    }
    return { nodes: all.filter((n) => matchesFilter(n, t.tsel) || (n.dl && n.k !== "entity" && usedTypes.has(n.id))), edges: data.edges };
  };
  let t: DialTime = initialTime(localDay(new Date())), hops: Hops = 2, gates: Gates = {}, raf = 0, infer = false, theme = themeMode();
  let m = dialModel(shown());
  if (ctx.store) addTopics(ctx.store, all.map((n) => n.d));
  const popDays = allDaysOf(all);
  const vs = ctx.visit, vstore: VisitStore | null = vs ? vs.store ?? (typeof localStorage === "undefined" ? null : localStorage) : null;
  const vspace = vs ? (ctx.visitScope ? `${vs.space}|${ctx.visitScope}` : vs.space) : "";
  const now = vs?.now?.() ?? Date.now(), at = new Date(now).toISOString();
  const prev = vs && vstore ? readVisit(vstore, vspace) : null, since = prev ? sinceVisit(m, prev, t) : null, fresh = new Set(since?.fresh || []);
  const back = isFresh(prev, now) ? restoreVisit(initialDial(m, t), m, prev, t) : null, restored = back?.state ?? null;
  if (restored && prev) { hops = prev.hops; infer = prev.infer; }
  let seed: Seed | null = restored ? null : (since?.fresh.length ? seedOf(m, t, fresh) : null) ?? seedOf(m, t), chip = !restored;
  let onto: { key: string; force: DecisionsInForce | null } = { key: "", force: null };
  const reduced = () => !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const seedPair = restored ? { closed: restored, open: restored } : seedEntry(initialDial(m, t), m, seed);
  const closed = restored ? seedPair.closed : { ...seedPair.closed, all: true };
  const open = restored ? seedPair.open : setAll(seedPair.open, m, true);
  let st: DialState = closed, user: Zone | null = null, pend = true, moving = false, fan: string | null = null, marks = new Set<string>(), gid = 0, MID = 350, HV = 700, lastHV = 0, fitH = 0;
  let userDirty = false, lastCardId: string | null = "__init__";
  const cy = new Map<string, number>(), P = new Map<string, Place>(), EL = new Map<string, SVGGElement>(), dotEl = new Map<string, Element | null>(), newEl = new Map<string, Element | null>(), dimmed = new Set<string>();

  host.innerHTML = `<div class="cmp dial"><div class="dial-bar" role="toolbar"></div><div class="dial-body"><div class="dial-scroll"><div class="dial-box">`
    + `<svg class="dial-g" id="cmp-g" viewBox="0 0 ${VBW} 700" role="group" aria-label="${esc(C.label)}">`
    + `<path class="dial-bd" d="M${BX} 70V650"/><text class="rl" x="40" y="44">${esc(C.work)}</text><text class="rl" x="${BX}" y="44" text-anchor="middle">${esc(C.boundary)}</text><text class="rl" x="${VBW - 40}" y="44" text-anchor="end">${esc(C.data)}</text>`
    + `<rect class="zone" data-z="L" x="0" y="60" width="${BX - 110}" height="2400" tabindex="0" role="slider" aria-label="${esc(C.work)}"/>`
    + `<rect class="zone" data-z="B" x="${BX - 110}" y="60" width="220" height="2400" tabindex="0" role="slider" aria-label="${esc(C.boundary)}"/>`
    + `<rect class="zone" data-z="D" x="${BX + 110}" y="60" width="${VBW - BX - 110}" height="2400" tabindex="0" role="slider" aria-label="${esc(C.data)}"/>`
    + `<g class="dial-lines"></g><g class="dial-nodes" id="cmp-nodes"></g><g class="dial-sat"></g></svg><div class="dial-tip" hidden></div></div></div></div></div>`;
  const root = host.querySelector<HTMLElement>(".dial")!, bar = root.querySelector<HTMLElement>(".dial-bar")!, svg = root.querySelector<SVGSVGElement>(".dial-g")!;
  const gLines = svg.querySelector(".dial-lines")!, gNodes = svg.querySelector(".dial-nodes")!, gSat = svg.querySelector(".dial-sat")!, bline = svg.querySelector(".dial-bd")!;
  const box = root.querySelector<HTMLElement>(".dial-box")!, scroller = root.querySelector<HTMLElement>(".dial-scroll")!, tip = root.querySelector<HTMLElement>(".dial-tip")!;
  const side = document.createElement("aside"); side.className = "dial-card"; side.setAttribute("aria-live", "polite");
  side.dataset.sheet = "closed"; side.dataset.mode = "summary";
  const summaryEl = document.createElement("div"); summaryEl.className = "dial-summary";
  const detailSlot = document.createElement("div"); detailSlot.className = "dial-detail"; detailSlot.hidden = true;
  side.append(summaryEl, detailSlot);
  root.querySelector(".dial-body")!.append(side);
  let detailOpen = false;
  const syncSheet = () => { side.dataset.sheet = detailOpen || !!st.sel ? "open" : "closed"; };
  const setDetailOpen = (on: boolean) => {
    detailOpen = on;
    summaryEl.hidden = on;
    detailSlot.hidden = !on;
    side.dataset.mode = on ? "detail" : "summary";
    syncSheet();
  };
  const tools = document.createElement("span"); tools.className = "cmp-tools"; tools.innerHTML = toolsHTML();
  const pop = document.createElement("div"); pop.className = "cmp-side cmp-pop"; pop.setAttribute("role", "dialog"); pop.hidden = true; document.body.append(pop);
  let popKind: "time" | "filter" | "legend" | null = null;
  const ac = new AbortController(), sig = { signal: ac.signal };
  const nodeOf = (id: string) => m.byId.get(id);
  const title = (id: string) => (id === NO_TYPE ? C.noType : id.startsWith("G:") ? C.group[id.slice(2) as GroupKey] : m.classes.get(id)?.t || nodeOf(id)?.t || id);
  const nm = (id: string) => esc(title(id));
  const tops = () => st.wings.B.items;
  const isTop = (id: string) => tops().includes(id);
  const isSub = (id: string) => !isTop(id) && (m.classes.has(id) || id === NO_TYPE) && !!st.wings[dataKey(id)];
  const groupCount = (g: GroupKey) => (m.work.get(g) || []).length;
  const fam = (id: string) => (m.classes.has(id) || id === NO_TYPE ? familyVar(m, id) : nodeOf(id)?.k === "entity" ? familyVar(m, m.classOf.get(id) || NO_TYPE) : POINT);
  const topicCol = (id: string) => topicTint(dom(id), theme);
  const famCount = (top: string) => [...m.members].filter(([sub]) => m.topOf(sub) === top || (top === NO_TYPE && sub === NO_TYPE)).reduce((a, [, l]) => a + l.filter((e) => listed(e, t)).length, 0);
  const isEnded = (id: string) => { const n = nodeOf(id); return n ? ended(n, t) : m.classes.has(id) && classTime(m, id, t).ended; };
  const isEnding = (id: string) => { const n = nodeOf(id); return !!n && !!n.vu && !ended(n, t) && listed(n, t); };
  const tag = (id: string) => { const n = nodeOf(id); if (!n?.vu) return ""; const md = n.vu.slice(5, 10);
    return isEnded(id) ? ` <tspan class="el end">${esc(C.endedOn(md))}</tspan>` : isEnding(id) ? ` <tspan class="el">${esc(C.until(md))}</tspan>` : ""; };

  function save() { if (vs && vstore) writeVisit(vstore, vspace, visitOf(st, hops, infer, at)); }
  function notifyFilter() {
    if (!ctx.onFilter) return;
    const ids = new Set(all.filter((n) => matchesFilter(n, t.tsel)).map((n) => n.id));
    ctx.onFilter(ids, all.length);
  }
  function paintTools() {
    const tBtn = tools.querySelector<HTMLElement>('[data-pop="time"]');
    if (tBtn) {
      tBtn.setAttribute("aria-pressed", String(!!t.tsel));
      tBtn.classList.toggle("on", !!t.tsel);
    }
    const fBtn = tools.querySelector<HTMLElement>('[data-pop="filter"]');
    if (fBtn) {
      const active = koff.length > 0;
      fBtn.setAttribute("aria-pressed", String(active));
      fBtn.classList.toggle("on", active);
      fBtn.innerHTML = active
        ? `${esc(COPY.ui.compass.filter)} <span class="dial-fbadge">${KINDS.length - koff.length}/${KINDS.length}</span>`
        : esc(COPY.ui.compass.filter);
    }
  }
  function paintFilters() {
    const slot = bar.querySelector<HTMLElement>("[data-dial-filters]");
    if (!slot) return;
    const chips: string[] = [];
    if (t.tsel) {
      const label = timePreset === "7" ? COPY.ui.compass.days(7) : timePreset === "30" ? COPY.ui.compass.days(30) : `${t.tsel[0] === "0000-01-01" ? COPY.ui.compass.start : t.tsel[0]} ~ ${t.tsel[1]}`;
      chips.push(`<button class="chip active dial-fchip" type="button" data-clear-filter="time">${esc(C.timeLabel)}: ${esc(label)} ×</button>`);
    }
    if (koff.length) chips.push(`<button class="chip active dial-fchip" type="button" data-clear-filter="kinds">${esc(C.kindsFiltered(KINDS.length - koff.length, KINDS.length))} ×</button>`);
    if (hops !== 2) chips.push(`<button class="chip active dial-fchip" type="button" data-clear-filter="hops">${esc(C.hop(hops))} ×</button>`);
    if (infer) chips.push(`<button class="chip active dial-fchip" type="button" data-clear-filter="infer">${esc(C.inferredShort)} ×</button>`);
    if (!chips.length) { slot.hidden = true; slot.innerHTML = ""; return; }
    slot.hidden = false;
    slot.innerHTML = chips.join("") + `<button class="btn btn-sm dial-freset" type="button" data-clear-filter="all">${esc(C.filterClearAll)}</button>`;
  }
  function paintBar() {
    bar.innerHTML = barHTML(hops, expandModeOf(st), infer, since);
    bar.querySelector(".dial-bar-start")!.append(tools);
    paintTools();
    paintFilters();
  }
  function loadOnto() {
    const id = st.sel, isEnt = !!id && nodeOf(id)?.k === "entity", key = isEnt ? briefKey(id!, t.asOf) : "";
    if (key === onto.key) return; onto = { key, force: null };
    if (!key || !ctx.brief) return;
    ctx.brief(id!, t.asOf).then((b) => { if (onto.key === key) { onto = { key, force: forceOf(b) }; pend = true; kick(); } }, () => {});
  }

  function mk(id: string, html: string) {
    let g = EL.get(id);
    if (!g) { g = document.createElementNS("http://www.w3.org/2000/svg", "g"); g.setAttribute("class", "it node"); g.dataset.id = id; gNodes.append(g); EL.set(id, g); }
    g.innerHTML = html;
    dotEl.set(id, g.querySelector(".dot")); newEl.set(id, g.querySelector(".dial-new"));
    return g;
  }
  const dot = (x: number) => `<circle class="dot" r="2.8" cx="${x}" cy="-9" visibility="hidden"/>`;
  const workMeta = new Map<string, { gk: GroupKey; n: DialNode }>(), entMeta = new Map<string, { sub: string; e: DialNode }>();
  const shownEl = new Set<string>();
  function ensureNode(id: string): SVGGElement | undefined {
    const have = EL.get(id); if (have) return have;
    const wm = workMeta.get(id);
    if (wm) {
      const { gk, n } = wm, k = n.k === "doc" ? "doc" : gk, e = ended(n, t), f = e ? mix(POINT, 55) : isRecent(n, t.asOf) ? POINT : mix(POINT, 62);
      const jb = bridgesOf(m, n.id, t).length ? `<g transform="translate(15 0)">${shape("bridge", 0, 0, 4.2, mix(POINT, 80))}</g>` : "";
      return mk(n.id, `<circle class="selr" r="12"/>${dot(12)}${jb}${shape(k, 0, 0, 6, f, e)}${fresh.has(n.id) ? `<circle class="dial-new" cx="-7" cy="-7" r="2"/>` : ""}<text class="nl${e ? " mute" : ""}" x="-13" y="4.5" text-anchor="end">${esc(short(n.t, 18))}${tag(n.id)}</text>`);
    }
    const em = entMeta.get(id);
    if (em) {
      const { sub, e } = em, en = ended(e, t), c = familyVar(m, sub), t2 = (e.ty || [])[1] ? `<rect x="-10" y="5" width="6" height="6" rx="2" style="fill:${familyVar(m, m.subOf(classId(e.ty![1])))}"/>` : "";
      return mk(e.id, `<circle class="selr" r="11"/>${dot(-12)}${t2}${shape("datum", 0, 0, 5.5, en ? mix(c, 55) : c, en)}<text class="nl${en ? " mute" : ""}" x="13" y="4.5">${esc(short(e.t, 16))}${tag(e.id)}</text>`);
    }
    return undefined;
  }
  function build() {
    for (const g of EL.values()) g.remove(); EL.clear(); dotEl.clear(); newEl.clear(); dimmed.clear(); workMeta.clear(); entMeta.clear(); shownEl.clear();
    const lazy = all.length > 200;
    for (const gk of m.groups) {
      const r = 6 + 1.1 * Math.sqrt(Math.max(1, groupCount(gk)));
      mk("G:" + gk, `<circle class="selr" r="${f1(r + 6)}"/>${shape(gk, 0, 0, r, POINT)}<text class="gl" x="${f1(r + 10)}" y="5">${esc(C.group[gk])} <tspan class="cnt"></tspan></text><text class="el pos" x="${f1(r + 10)}" y="22"></text>`);
      for (const n of m.work.get(gk) || []) if (listed(n, t)) { workMeta.set(n.id, { gk, n }); if (!lazy) ensureNode(n.id); }
    }
    for (const id of tops()) {
      const none = id === NO_TYPE, c = none ? mix(FAMILY_NONE, 60) : fam(id);
      mk(id, `<circle class="selr" r="18"/>${dot(-14)}${shape("concept", 0, 0, 12, c)}<text class="gl" x="20" y="5" style="fill:${none ? "var(--c-soft)" : c}">${esc(short(title(id), 16))}</text><text class="el" x="20" y="21">${famCount(id)}</text>`);
      for (const k of m.kids.get(id) || []) {
        if (k === id) continue;
        const w = st.wings[dataKey(k)], cnt = w ? w.items.length : 0, r = 5 + 1.1 * Math.sqrt(Math.max(1, cnt)), e = isEnded(k), cc = fam(k);
        mk(k, `<circle class="selr" r="${f1(r + 6)}"/>${dot(-12)}${shape("concept", 0, 0, r, e ? mix(cc, 55) : mix(cc, 75), e)}<text class="gl sub${e ? " mute" : ""}" x="${f1(-r - 10)}" y="5" text-anchor="end">${esc(short(title(k), 16))} ${cnt}${e ? ` <tspan class="el end">${esc(C.state.ended)}</tspan>` : ""}</text><text class="el pos" x="${f1(-r - 10)}" y="21" text-anchor="end"></text>`);
      }
    }
    for (const [sub, list] of m.members) for (const e of list) if (listed(e, t)) { entMeta.set(e.id, { sub, e }); if (!lazy) ensureNode(e.id); }
    if (!lazy) for (const el of EL.values()) el.setAttribute("visibility", "hidden");
  }

  const win = (a: number) => Math.max(0, Math.min(1, SLOT / 2 + .5 - a));
  function stackQ<Q extends { ext: number }>(list: Q[], gap: number) {
    const tot = list.reduce((s, q) => s + q.ext, 0) + gap * Math.max(0, list.length - 1); let y = Math.max(90, MID - tot / 2);
    return list.map((q) => { const c = y + q.ext / 2; y += q.ext + gap; return { ...q, cy: c }; });
  }
  function layout() {
    P.clear(); cy.clear();
    const closedExt = 76;
    const Lq = m.groups.map((g) => { const w = st.wings[workKey(g)]; const openExt = Math.max(88, Math.min(SLOT, w.items.length) * 34 + 38); return { g, w, ext: closedExt + (openExt - closedExt) * w.u }; });
    const kids = (m.kids.get(st.top) || []).filter((k) => st.wings[dataKey(k)]);
    const Dq = kids.map((k) => { const w = st.wings[dataKey(k)]; const openExt = Math.max(88, Math.min(SLOT, w.items.length) * 32 + 38); return { k, w, ext: closedExt + (openExt - closedExt) * w.u }; });
    const tot = (q: { ext: number }[]) => q.reduce((s, x) => s + x.ext, 0) + 24 * Math.max(0, q.length - 1);
    MID = Math.max(350, fitH / 2, 90 + Math.max(tot(Lq), tot(Dq)) / 2); HV = Math.max(700, 2 * MID);
    for (const { g, w, cy: c } of stackQ(Lq, 24)) {
      cy.set(workKey(g), c); const r = 6 + 1.1 * Math.sqrt(Math.max(1, groupCount(g)));
      P.set("G:" + g, { x: GX, y: c, r, o: 1, s: 1, vis: true });
      if (w.u > .01 && w.items.length) {
        const lo = Math.max(0, Math.floor(w.pos) - SLOT), hi = Math.min(w.items.length - 1, Math.ceil(w.pos) + SLOT);
        for (let i = lo; i <= hi; i++) { const id = w.items[i], sl = i - w.pos, dy = sl * 34, a = Math.abs(sl), x = GX + 70 - Math.sqrt(Math.max(0, 220 * 220 - dy * dy)), u = w.u, o = u * win(a);
          if (o > .02) P.set(id, { x: GX + (x - GX) * u, y: c + dy * u, r: 6, o, s: (.4 + .6 * u) * (1 - .08 * Math.min(a, 3) / 3), vis: o > .5, foc: a < .5 && u > .9 }); }
      }
    }
    const T = tops(), n = T.length, gapB = 68, hf = Math.floor(n / 2), B = st.wings.B;
    T.forEach((id, i) => { const sl = mod(i - B.pos + hf, n) - hf; let o = 1, y = MID + sl * gapB;
      if (sl > n - 1 - hf) { const f = sl - (n - 1 - hf); y = MID + (sl - n) * gapB; o = f; }
      P.set(id, { x: BX, y, r: 12, o, s: 1, vis: o > .5, foc: Math.abs(sl) < .5 }); });
    const V0 = st.wings.V.u;
    for (const top of T) for (const k of m.kids.get(top) || []) if (k !== top && !kids.includes(k)) { const tp = P.get(top)!; P.set(k, { x: BX, y: tp.y, r: 7, o: 0, s: .35, vis: false }); }
    for (const { k, w, cy: c } of stackQ(Dq, 24)) {
      cy.set(dataKey(k), c); const r = 5 + 1.1 * Math.sqrt(Math.max(1, w.items.length));
      if (k !== st.top) P.set(k, { x: BX + (DX - BX) * V0, y: c, r, o: V0, s: .4 + .6 * V0, vis: V0 > .5, foc: false });
      const u = w.u * V0;
      if (u > .01 && w.items.length) {
        const lo = Math.max(0, Math.floor(w.pos) - SLOT), hi = Math.min(w.items.length - 1, Math.ceil(w.pos) + SLOT);
        for (let i = lo; i <= hi; i++) { const id = w.items[i], sl = i - w.pos, dy = sl * 32, a = Math.abs(sl), x = DX - 70 + Math.sqrt(Math.max(0, 220 * 220 - dy * dy)), o = u * win(a);
          if (o > .02) P.set(id, { x: DX + (x - DX) * u, y: c + dy * u, r: 5.5, o, s: (.4 + .6 * u) * (1 - .08 * Math.min(a, 3) / 3), vis: o > .5, foc: a < .5 && u > .9 }); }
      }
    }
  }
  const dimOf = (id: string) => { const n = raw.get(id); return n && outOfRange(n, t.tsel) ? RANGE_DIM : 1; };
  function paint() {
    if (HV !== lastHV) { lastHV = HV; svg.setAttribute("viewBox", `0 0 ${VBW} ${f1(HV)}`); bline.setAttribute("d", `M${BX} 70V${f1(HV - 50)}`); }
    const nextShown = new Set<string>();
    for (const [id, p] of P) {
      if (p.o <= .02) continue;
      const el = ensureNode(id); if (!el) continue;
      nextShown.add(id);
      el.setAttribute("visibility", "visible"); el.setAttribute("transform", `translate(${f1(p.x)} ${f1(p.y)}) scale(${p.s.toFixed(3)})`);
      el.setAttribute("opacity", (p.o * dimOf(id)).toFixed(3)); el.classList.toggle("focus", !!p.foc); el.classList.toggle("on", id === st.sel); el.classList.toggle("sel", id === st.sel);
      const d = dotEl.get(id); if (d) d.setAttribute("visibility", marks.has(id) && id !== st.sel ? "visible" : "hidden");
      const nw = newEl.get(id); if (nw) nw.setAttribute("visibility", fresh.has(id) ? "visible" : "hidden");
    }
    for (const id of shownEl) if (!nextShown.has(id)) { const el = EL.get(id); if (el) el.setAttribute("visibility", "hidden"); }
    shownEl.clear(); for (const id of nextShown) shownEl.add(id);
    for (const g of m.groups) { const w = st.wings[workKey(g)], el = EL.get("G:" + g); if (!el) continue;
      el.querySelector(".cnt")!.textContent = String(w.items.length);
      el.querySelector(".pos")!.textContent = !w.items.length ? C.empty : w.open ? `↕ ${C.at(Math.round(w.target) + 1, w.items.length)}` : ""; }
    for (const top of tops()) for (const k of m.kids.get(top) || []) { const w = st.wings[dataKey(k)], el = EL.get(k); if (!el || !w || k === top) continue;
      el.querySelector(".pos")!.textContent = !w.items.length ? C.noEntities : w.open ? `↕ ${C.at(Math.round(w.target) + 1, w.items.length)}` : ""; }
  }

  function reachableNodes(id: string, maxHops: Hops): string[] {
    const out = new Set<string>();
    const first = neighbours(m, id, t, C.rel);
    let front = first.map((x) => x.id);
    for (const x of front) out.add(x);
    for (const b of bridgesOf(m, id, t)) for (const e of bridgeEnds(m, b.id)) if (e !== id) out.add(e);
    for (let h = 2; h <= maxHops; h++) {
      const next: string[] = [];
      for (const x of front) {
        for (const y of neighbours(m, x, t, C.rel)) {
          if (y.id === id || out.has(y.id)) continue;
          out.add(y.id);
          next.push(y.id);
        }
      }
      front = next.slice(0, 80);
    }
    return [...out];
  }

  function tick() {
    raf = 0; const r = frame(st, m, reduced()); st = r.state; layout(); paint();
    if (r.moving) { if (!moving) { moving = true; gLines.innerHTML = ""; gSat.innerHTML = ""; } raf = requestAnimationFrame(tick); return; }
    if (moving || user || pend) { moving = false; pend = false; settle(); }
  }
  function kick() { if (!raf) raf = requestAnimationFrame(tick); }
  function settle() {
    if (user) { const z = user; user = null; st = followFrom(st, m, z); if (st.pending) { pend = true; kick(); return; } }
    const notify = userDirty;
    userDirty = false;
    loadOnto(); save();
    marks = new Set(st.sel ? reachableNodes(st.sel, hops) : []);
    paint(); drawLines(); card();
    if (notify) {
      if (st.sel) ctx.onSelect?.(st.sel);
      else ctx.onDeselect?.();
    }
  }

  function repOf(id: string): string | null {
    const p = P.get(id); if (p && p.vis) return id; const n = nodeOf(id);
    if (n && isWork(n)) { const g = groupOf(n); return g ? "G:" + g : null; }
    if (n?.k === "entity") { const sub = m.classOf.get(id) || NO_TYPE, q = P.get(sub); return q && q.vis ? sub : m.topOf(sub); }
    if (m.classes.has(id)) { const par = m.classes.get(id)!.parent; return par && !(P.get(id) || { vis: false }).vis ? m.topOf(id) : id; }
    return null;
  }
  function junctions(id: string) {
    let s = "", sh = ""; const near = new Set<string>(), n = nodeOf(id); if (!n) return { s, sh, near };
    const single = n.k === "bridge", list = single ? [n] : bridgesOf(m, id, t); if (!list.length) return { s, sh, near };
    const A = single ? null : P.get(id); if (!single && (!A || !A.vis)) return { s, sh, near };
    const ends: { r: string; x: number; y: number; rad: number; cols: Set<string>; n: number }[] = [];
    for (const b of list) for (const e of bridgeEnds(m, b.id)) { if (e === id) continue; const r = repOf(e); if (!r) continue; const p = P.get(r); if (!p || p.o < .5) continue;
      let q = ends.find((z) => z.r === r); if (!q) { q = { r, x: p.x, y: p.y, rad: p.r || 6, cols: new Set(), n: 0 }; ends.push(q); } q.cols.add(topicCol(e)); q.n++; near.add(r); }
    const pts = single ? ends : [{ r: id, x: A!.x, y: A!.y, rad: A!.r, cols: new Set([topicCol(id)]), n: 1 }, ...ends]; if (pts.length < 2) return { s, sh, near };
    const hx = single ? Math.max(...pts.map((q) => q.x)) + 58 : A!.x + 64, hy = single ? pts.reduce((a, q) => a + q.y, 0) / pts.length : A!.y, R = 9;
    for (const q of pts) s += `<g>${ray("dr" + gid++, { x: hx, y: hy, r: R, c: [...q.cols][0] }, { x: q.x, y: q.y, r: q.rad, c: [...q.cols][0] }, q.r === id ? 2.2 : 1.4 + .5 * (q.n || 1), .6).svg}</g>`;
    const cols = [...new Set(pts.flatMap((q) => [...q.cols]))], cnt = list.length;
    sh += `<g class="it" data-hub="${esc(id)}" transform="translate(${f1(hx)} ${f1(hy)})"><circle r="${R + 7}" fill="transparent"/>${single ? `<circle r="${R + 5}" fill="none" style="stroke:${POINT}" stroke-width="2"/>` : ""}${hubArcs(R, cols)}<circle r="${f1(R * .34)}" style="fill:${MUTE}"/>${cnt > 1 ? `<text class="el strong" x="${R + 6}" y="-6">${esc(C.bridges(cnt))}</text>` : ""}</g>`;
    if (!single && fan === id && cnt > 1) list.forEach((b, i) => { const k = Math.floor(i / 2) + 1, fy = hy + (i % 2 ? -1 : 1) * k * 30, fx = hx + 10;
      s += `<g>${ray("dr" + gid++, { x: hx, y: hy, r: R, c: MUTE }, { x: fx, y: fy, r: 5, c: MUTE }, 1.2, .5).svg}</g>`;
      sh += `<g class="it" data-br="${esc(b.id)}" transform="translate(${f1(fx)} ${f1(fy)})"><circle r="10" fill="transparent"/>${hubArcs(5, [...new Set(bridgeEnds(m, b.id).map(topicCol))])}<circle r="1.8" style="fill:${MUTE}"/></g>`; });
    return { s, sh, near };
  }
  const KIND: Partial<Record<Nb["ty"] | "INFER" | "INHERIT", BeadKind>> = { INHERITS: "INHERITS", DERIVES: "DERIVES", ATTACH_DER: "DERIVES", SUPERSEDES: "SUPERSEDES", REL: "REL" };
  function drawLines() {
    gid = 0; let s = "", sh = ""; const id = st.sel; gLines.innerHTML = ""; gSat.innerHTML = "";
    for (const k of dimmed) EL.get(k)?.classList.remove("dim"); dimmed.clear();
    if (!id || (!nodeOf(id) && !m.classes.has(id) && id !== NO_TYPE)) return;
    const jx = junctions(id); s += jx.s; sh += jx.sh;
    const fin = (near: Set<string>) => { for (const k of shownEl) { const p = P.get(k), el = EL.get(k); if (p && p.vis && el && !near.has(k) && !k.startsWith("G:") && !isTop(k) && !isSub(k)) { el.classList.add("dim"); dimmed.add(k); } } gLines.innerHTML = s; gSat.innerHTML = sh; };
    if (nodeOf(id)?.k === "bridge") { fin(new Set(jx.near)); return; }
    const A0 = P.get(id); if (!A0 || !A0.vis) { fin(new Set([id, ...jx.near])); return; }
    const A: End = { x: A0.x, y: A0.y, r: A0.r, c: fam(id) }, isEnt = nodeOf(id)?.k === "entity", F = isEnt ? forceMap(onto.force, id) : null;
    type V = { rel: string; ty: Nb["ty"] | "INFER" | "INHERIT"; up: string | null; n: number; end: boolean; st: string; hop: number };
    const seen = new Map<string, V>(), miss: [string, string][] = [];
    const take = (nbs: Nb[], from: string, hop: number) => {
      for (const x of nbs) { const r = repOf(x.id); if (hop === 1 && isEnt && nodeOf(x.id)?.k === "entity" && r !== x.id) { miss.push([x.id, x.rel]); continue; }
        if (!r || r === id || r === from) continue; const key = hop === 1 ? r : from + ">" + r; if (hop > 1 && (seen.has(r) || seen.has(key))) continue;
        if (!seen.has(key)) seen.set(key, { rel: x.rel, ty: x.ty, up: x.up, n: 0, end: false, st: "", hop }); const v = seen.get(key)!; v.n++;
        if (isEnded(x.id)) v.end = true; const f = F?.get(x.id); if (f) v.st = f.st; }
    };
    const first = neighbours(m, id, t, C.rel); take(first, id, 1);
    let front = first.map((x) => x.id), done = new Set([id, ...front]);
    for (let h = 2; h <= hops; h++) { const next: string[] = [];
      for (const x of front) { const nb = neighbours(m, x, t, C.rel).filter((y) => !done.has(y.id)); const r = repOf(x); if (r) take(nb, r, h); for (const y of nb) { done.add(y.id); next.push(y.id); } }
      front = next.slice(0, 80); }
    if (infer) {
      if (F) {
        for (const [did, f] of F) { if (f.own) continue; const r = repOf(did); if (!r || seen.has(r + "~")) continue; seen.set(r + "~", { rel: f.st === "over" ? C.rel.inheritedOver : C.inherited, ty: "INHERIT", up: did, n: 1, end: false, st: f.st, hop: 1 }); }
      }
      if (isEnt) {
        for (const ty of nodeOf(id)?.ty || []) {
          let curCls: string | null = classId(ty);
          const visited = new Set<string>();
          while (curCls && !visited.has(curCls)) {
            visited.add(curCls);
            const top = m.topOf(curCls);
            if (!seen.has(top) && !seen.has(top + "~")) seen.set(top, { rel: C.inferred, ty: "INFER", up: null, n: 1, end: false, st: "", hop: 1 });
            for (const [a, , relTy] of m.adj.get(curCls) || []) {
              if (relTy === "ABOUT" || relTy === "GOVERNS" || relTy === "APPLIES_TO") {
                const r = repOf(a);
                if (r && r !== id && !seen.has(r) && !seen.has(r + "~"))
                  seen.set(r + "~", { rel: C.inherited, ty: "INHERIT", up: a, n: 1, end: false, st: "", hop: 1 });
              }
            }
            curCls = m.classes.get(curCls)?.parent ?? null;
          }
        }
      } else if (m.classes.has(id)) {
        let curCls: string | null = m.classes.get(id)?.parent ?? null;
        const visited = new Set<string>([id]);
        while (curCls && !visited.has(curCls)) {
          visited.add(curCls);
          for (const [a, , relTy] of m.adj.get(curCls) || []) {
            if (relTy === "ABOUT" || relTy === "GOVERNS" || relTy === "APPLIES_TO") {
              const r = repOf(a);
              if (r && r !== id && !seen.has(r) && !seen.has(r + "~"))
                seen.set(r + "~", { rel: C.inherited, ty: "INHERIT", up: a, n: 1, end: false, st: "", hop: 1 });
            }
          }
          curCls = m.classes.get(curCls)?.parent ?? null;
        }
      } else if (isWork(nodeOf(id))) {
        const clsTargets = first.filter((nb) => m.classes.has(nb.id)).map((nb) => nb.id);
        for (const tc of clsTargets) {
          const desc = new Set<string>([tc]);
          let grew = true;
          while (grew) {
            grew = false;
            for (const [cid, clsObj] of m.classes) if (clsObj.parent && desc.has(clsObj.parent) && !desc.has(cid)) { desc.add(cid); grew = true; }
          }
          for (const dc of desc) {
            for (const ent of m.members.get(dc) || []) {
              const r = repOf(ent.id);
              if (r && r !== id && !seen.has(r) && !seen.has(r + "~"))
                seen.set(r + "~", { rel: C.inferred, ty: "INFER", up: null, n: 1, end: false, st: "", hop: 1 });
            }
          }
        }
      }
    }
    const near = new Set([id, ...[...seen.keys()].map((k) => k.replace(/~$/, "").split(">").pop()!), ...jx.near]);
    for (const [rk, v] of seen) {
      const parts = rk.replace(/~$/, "").split(">"), r = parts.pop()!, from = parts.length ? parts[0] : id;
      const B0 = P.get(r), F0 = from === id ? A0 : P.get(from); if (!B0 || B0.o < .5 || !F0) continue;
      const a: End = { x: F0.x, y: F0.y, r: F0.r, c: fam(from) }, b: End = { x: B0.x, y: B0.y, r: B0.r, c: fam(r) };
      const thin = v.ty === "ATTACH" || v.ty === "ATTACH_DER", danger = v.st === "conflict", far = v.hop > 1;
      const q: Seg = v.ty === "INFER" || v.ty === "INHERIT" ? dline(a, b, danger ? DANGER : v.ty === "INHERIT" ? mix(POINT, 70) : MUTE)
        : far ? ray("dl" + gid++, { ...a, c: mix(a.c, 65) }, { ...b, c: mix(b.c, 65) }, 1.1, .35)
        : ray("dl" + gid++, danger ? { ...a, c: DANGER } : a, danger ? { ...b, c: DANGER } : b, thin ? 1.6 : 2.4, .6);
      const mx = (q.x0 + q.x1) / 2, my = (q.y0 + q.y1) / 2, kind = KIND[v.ty]; let bd = "";
      if (kind && !far) { const upP = v.up === id || v.up === from ? a : v.up ? b : a, dnP = upP === a ? b : a;
        bd = bead(mx, my, Math.atan2(dnP.y - upP.y, dnP.x - upP.x), v.ty === "INFER" ? MUTE : danger ? DANGER : (upP === a ? a.c : b.c), kind); }
      const word = v.st === "conflict" ? C.field.conflict : v.st === "over" && v.ty !== "INHERIT" ? C.field.overridden : v.rel;
      const op = far ? (v.hop === 2 ? .6 : .38) : v.end || v.st === "over" ? .45 : 1;
      s += `<g style="opacity:${op}">${q.svg}${bd}${!far && (Math.hypot(q.x1 - q.x0, q.y1 - q.y0) > 120 || danger) ? `<text class="el${danger ? " end" : ""}" x="${f1(mx)}" y="${f1(my - 9)}" text-anchor="middle">${esc(word)}${v.n > 1 ? " " + v.n : ""}</text>` : ""}</g>`;
    }
    const k = Math.min(miss.length, 8);
    miss.slice(0, 8).forEach(([x, rel], j) => { const e = nodeOf(x)!, y = A0.y + (j - (k - 1) / 2) * 32, c = fam(x);
      s += `<g>${ray("ds" + gid++, { ...A, c: MUTE }, { x: SAT_X, y, r: 5, c }, 1.8, .6).svg}</g>`;
      sh += `<g class="it sat" data-sat="${esc(x)}" transform="translate(${SAT_X} ${f1(y)})">${shape("datum", 0, 0, 5, c)}<text class="el strong" x="11" y="0">${esc(short(e.t, 14))}</text><text class="el" x="11" y="13">${esc(rel)}</text></g>`; });
    fin(near);
  }

  function card() {
    const L = openWork(st), Dk = openData(st), id = st.sel;
    if (id !== lastCardId) { lastCardId = id; side.scrollTop = 0; }
    const focusL = L ? focusOf(st, L) : null, focusD = Dk ? focusOf(st, Dk) : null;
    const hasD = (m.kids.get(st.top) || []).some((k) => (st.wings[dataKey(k)]?.items.length ?? 0) > 0);
    const pendKids = st.pending ? (m.kids.get(st.pending.top) || []).filter((k) => (st.wings[dataKey(k)]?.items.length ?? 0) > 0) : [];
    const dataText = Dk ? `${nm(Dk.slice(2))}${focusD ? ` · ${nm(focusD)}` : ""}`
      : st.pending && pendKids.length && (st.all || !!openWork(st) || !!st.pending.sub) ? nm(st.pending.sub || pendKids[0])
      : `<span class="mut">${esc(hasD ? C.folded : C.noEntities)}</span>`;
    let h = `<button class="btn btn-sm dial-sheet-close" type="button" data-sheet-close aria-label="${esc(COPY.ui.viewx.railClose)}">×</button>`
      + (chip && seed ? `<p class="dial-seed">${esc(seedText(seed))}</p>` : "")
      + `<div class="line3"><div><span class="mut">${esc(C.work)}</span><b>${focusL ? nm(focusL) : `<span class="mut">${esc(C.folded)}</span>`}</b></div>`
      + `<div><span class="mut">${esc(C.boundary)}</span><b>${st.top ? nm(st.top) : ""}</b></div>`
      + `<div><span class="mut">${esc(C.data)}</span><b>${dataText}</b></div></div>`;
    const n = id ? nodeOf(id) : undefined, cls = id && (m.classes.has(id) || id === NO_TYPE);
    if (!id || (!n && !cls)) { summaryEl.innerHTML = h + `<p class="mut">${esc(C.cardHint)}</p>`; syncSheet(); return; }
    const K = C.kind, kind = cls ? (isTop(id) ? K.top : K.sub) : (K as Record<string, string>)[n!.k] || "";
    h += `<span class="chip">${esc(kind)}</span>${isEnded(id) ? `<span class="chip end">${esc(C.state.ended)}</span>` : isEnding(id) ? `<span class="chip">${esc(C.state.ending)}</span>` : ""}${n && isRecent(n, t.asOf) ? `<span class="chip">${esc(C.state.fresh)}</span>` : ""}`;
    h += `<h3>${nm(id)}</h3><dl>`;
    if (n?.vf || n?.vu) { const f0 = n.vf ? n.vf.slice(0, 10) : "…"; h += `<dt>${esc(C.field.valid)}</dt><dd>${esc(n.vu ? `${f0} ~ ${n.vu.slice(0, 10)}` : C.from(f0))}</dd>`; }
    if (n && !n.dl && dom(id)) h += `<dt>${esc(C.field.topic)}</dt><dd><span class="dial-topic"><svg viewBox="-8 -8 16 16" aria-hidden="true">${topicRing(5.5, topicCol(id), 1.8)}</svg>${esc(dom(id))}</span></dd>`;
    const newer = (m.adj.get(id) || []).find(([a, b, ty]) => ty === "SUPERSEDES" && b === id && a !== id);
    if (newer) h += `<dt>${esc(C.field.newer)}</dt><dd>${nm(newer[0])}</dd>`;
    if (n?.k === "entity") {
      h += `<dt>${esc(C.field.types)}</dt><dd>${(n.ty || []).map((ty) => { const c = classId(ty), top = m.topOf(c); return `${esc(m.classes.get(c)?.t || ty)}${top !== c ? ` <span class="mut">${esc(C.superOf(title(top)))}</span>` : ""}`; }).join("<br>") || esc(C.noType)}</dd>`;
      const f = onto.force;
      if (f) {
        const via = (v: string) => (v === id ? C.thisEntity : C.via(title(v)));
        h += `<dt>${esc(C.field.force)}</dt><dd>${(f.decisions || []).map((d) => `${nm(d.id)} <span class="mut">${esc(via(d.via))}</span>`).join("<br>") || esc(C.none)}</dd>`;
        if (f.overridden?.length) h += `<dt>${esc(C.field.overridden)}</dt><dd>${f.overridden.map((d) => `<s>${nm(d.id)}</s> <span class="mut">← ${(d.by || []).map(nm).join(", ")}</span>`).join("<br>")}</dd>`;
        if (f.conflicts?.length) h += `<dt><span class="end">${esc(C.field.conflict)}</span></dt><dd>${f.conflicts.map((c) => (c.sides || []).map((x) => nm(x.id)).join("<br>")).join("<br>")}</dd>`;
      }
    }
    if (cls) h += `<dt>${esc(C.field.entities)}</dt><dd>${isTop(id) ? famCount(id) : st.wings[dataKey(id)]?.items.length ?? 0}</dd>`;
    if (n?.k === "bridge") h += `<dt>${esc(C.field.ends)}</dt><dd>${bridgeEnds(m, id).map((e) => `${nm(e)} <span class="mut">${esc(dom(e))}</span>`).join("<br>")}</dd>`;
    const bs = bridgesOf(m, id, t);
    if (bs.length) h += `<dt>${esc(C.bridges(bs.length))}</dt><dd>${bs.map((b) => esc(b.t)).join("<br>")}<br><span class="mut">${esc(fan === id ? C.fanOpen : C.fanShut)}</span></dd>`;
    const L1 = neighbours(m, id, t, C.rel);
    const totalH = hops > 1 ? reachableNodes(id, hops).length : L1.length;
    if (L1.length || totalH > L1.length) h += `<dt>${esc(hops > 1 ? C.hopsReach(hops, totalH) : C.hop1(L1.length))}</dt><dd>${L1.slice(0, 8).map((x) => `${nm(x.id)} <span class="mut">${esc(x.rel)}</span>`).join("<br>")}${L1.length > 8 ? `<br><span class="mut">${esc(C.andMore(L1.length - 8))}</span>` : ""}</dd>`;
    h += `</dl>`;
    if ((n || cls) && ctx.onOpen) h += `<p class="dial-open"><button class="btn btn-sm" type="button" data-open="${esc(id)}">${esc(C.details)}</button></p>`;
    summaryEl.innerHTML = h;
    syncSheet();
  }

  function scrollToZone(z: Zone, smooth = true) {
    const left = zoneScrollLeft(z, scroller.scrollWidth || 0, scroller.clientWidth || 0);
    if (smooth && !reduced() && typeof scroller.scrollTo === "function") scroller.scrollTo({ left, behavior: "smooth" });
    else scroller.scrollLeft = left;
  }

  function syncSelPaint() { marks = new Set(st.sel ? reachableNodes(st.sel, hops) : []); paint(); }
  function snapState(s: DialState): DialState {
    for (let i = 0; i < 16; i++) {
      const r = frame(s, m, true);
      s = r.state;
      if (!r.moving) break;
    }
    return s;
  }
  function snapNow(next: DialState, followWork = false) {
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    moving = false; pend = false; user = null; userDirty = false;
    let s = snapState(next);
    if (followWork) s = snapState(followFrom(s, m, "L"));
    st = s;
    layout(); loadOnto(); save();
    syncSelPaint(); drawLines(); card(); paintBar();
  }
  function set(next: DialState, zone: Zone | null = null) { st = next; if (zone) user = zone; pend = true; kick(); }
  function setUser(next: DialState, zone: Zone | null = null) { userDirty = true; set(next, zone); }
  function pickChip() { if (chip) chip = false; }
  function pick(id: string, fromUser = false) {
    if (timer) { window.clearTimeout(timer); timer = 0; st = applyPending(open, m); }
    fresh.delete(id); pickChip();
    const n = nodeOf(id), work = isWork(n), zone: Zone | null = work ? "L" : n?.k === "entity" ? "D" : isTop(id) ? "B" : null;
    const next = work ? revealWork(st, m, id) : selectNode(st, m, id);
    if (fromUser) setUser(next, zone);
    else snapNow(next, work);
    if (zone && root.classList.contains("dial-narrow")) scrollToZone(zone);
  }

  const toSvg = (e: { clientX: number; clientY: number }, rect?: { left: number; top: number; width: number }) => {
    const r = rect ?? svg.getBoundingClientRect(), k = VBW / (r.width || VBW);
    return { x: (e.clientX - r.left) * k, y: (e.clientY - r.top) * k };
  };
  const wingHalf = (k: string) => {
    if (k === "B") return Math.max(90, Math.ceil(tops().length / 2) * 68 + 24);
    const w = st.wings[k];
    return Math.min(SLOT, w ? w.items.length : 0) * (k.startsWith("D:") ? 16 : 17) + 32;
  };
  const nearest = (pre: "L:" | "D:", y: number) => { let best: string | null = null, bd = Infinity;
    for (const [k, w] of Object.entries(st.wings)) if (k.startsWith(pre) && w.open && w.items.length) {
      const c = cy.get(k) ?? MID, d = Math.abs(c - y);
      if (inBand(y, c, wingHalf(k)) && d < bd) { bd = d; best = k; }
    } return best; };
  const nearestClosed = (pre: "L:" | "D:", y: number, allow: (k: string) => boolean) => { let best: string | null = null, bd = Infinity;
    for (const k of Object.keys(st.wings)) if (k.startsWith(pre) && allow(k)) {
      const c = cy.get(k) ?? MID, d = Math.abs(c - y);
      if (d < bd) { bd = d; best = k; }
    } return best; };
  const wingAt = (x: number, y: number) => (x < BX - 110 ? nearest("L:", y) : x < BX + 110 ? (inBand(y, MID, wingHalf("B")) ? "B" : null) : nearest("D:", y));
  const overflowY = () => (scroller.scrollHeight || 0) > (scroller.clientHeight || 0) + 2;
  const zoneOfKey = (k: string): Zone => (k === "B" ? "B" : k.startsWith("L:") ? "L" : "D");
  function step(k: string, by: number) { pickChip(); setUser(stepWing(st, k, by), zoneOfKey(k)); }

  svg.addEventListener("wheel", (e) => { const p = toSvg(e); let k = wingAt(p.x, p.y);
    if (!k) {
      const zone: Zone = p.x < BX - 110 ? "L" : p.x < BX + 110 ? "B" : "D";
      if (zone === "B") {
        if (tops().length > 1) k = "B";
      } else {
        const pre = zone === "L" ? "L:" : "D:";
        const valid = (wk: string) => wk.startsWith(pre) && st.wings[wk].items.length > 0 && (zone === "L" || (m.kids.get(st.top) || []).includes(wk.slice(2)));
        const cand = nearestClosed(pre, p.y, valid);
        if (cand) {
          e.preventDefault();
          const opened = openSide(st, cand, true);
          const focusId = focusOf(opened, cand);
          setUser({ ...opened, ...(focusId ? { sel: focusId } : {}) }, zone);
          paintBar();
          return;
        }
        if (zone === "D" && tops().length > 1) k = "B";
      }
    }
    if (!k) return;
    const len = k === "B" ? tops().length : st.wings[k].items.length;
    const pos = k === "B" ? 0 : Math.round(st.wings[k].target);
    if (!wheelCanScrollWing(k, pos, len, e.deltaY, overflowY(), st.all, SLOT)) return;
    e.preventDefault();
    const r = wheelStep(gates, k, e.deltaY, e.deltaMode, performance.now()); gates = r.gates; if (r.step) step(k, r.step); }, { passive: false, signal: ac.signal });
  let drag: { k: string | null; y: number; cx: number; cy: number; sl: number; st: number; t0: number; moved: boolean; acc: number; axis: SwipeAxis; rect: { left: number; top: number; width: number } } | null = null;
  let zoom = 1, pinch: { d0: number; z0: number } | null = null;
  const ptrs = new Map<number, { x: number; y: number }>();
  const ptrDist = () => { const a = [...ptrs.values()]; return a.length >= 2 ? Math.hypot(a[0].x - a[1].x, a[0].y - a[1].y) : 0; };
  const applyZoom = (z: number) => { zoom = z; const base = root.classList.contains("dial-narrow") ? 220 : 100;
    box.style.width = zoom > 1.01 ? `${(base * zoom).toFixed(1)}%` : ""; fit(); };
  svg.addEventListener("pointerdown", (e) => { if ((e.target as Element).closest("[data-sat],[data-hub],[data-br]")) return;
    ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (ptrs.size >= 2) { drag = null; pinch = { d0: ptrDist(), z0: zoom }; return; }
    const rect = svg.getBoundingClientRect(), p = toSvg(e, rect), rawK = wingAt(p.x, p.y);
    const k = rawK && rawK !== "B" && overflowY() && (st.wings[rawK].items.length <= 1 || (st.all && st.wings[rawK].items.length <= SLOT)) ? null : rawK;
    drag = { k, y: p.y, cx: e.clientX, cy: e.clientY, sl: scroller.scrollLeft, st: scroller.scrollTop, t0: k && k !== "B" ? st.wings[k].target : 0, moved: false, acc: 0, axis: null, rect }; svg.setPointerCapture?.(e.pointerId); }, sig);
  svg.addEventListener("pointermove", (e) => {
    if (ptrs.has(e.pointerId)) ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pinch && ptrs.size >= 2) { applyZoom(pinchZoom(pinch.z0, pinch.d0, ptrDist())); return; }
    if (!drag) return;
    const dx = e.clientX - drag.cx, cdy = e.clientY - drag.cy;
    if (!drag.axis) { drag.axis = swipeAxis(dx, cdy); if (!drag.axis) return; drag.moved = true; }
    if (drag.axis === "x" || !drag.k) { scroller.scrollLeft = drag.sl - dx; if (!drag.k) scroller.scrollTop = drag.st - cdy; return; }
    const dy = toSvg(e, drag.rect).y - drag.y;
    if (drag.k === "B") { const r = boundaryDrag(dy, drag.acc); drag.acc = r.done; if (r.step) step("B", r.step); return; }
    const w = st.wings[drag.k], tg = wingDrag(drag.t0, dy, w.items.length, drag.k.startsWith("D:"));
    st = { ...st, wings: { ...st.wings, [drag.k]: { ...w, target: tg, pos: tg } } }; if (!moving) { moving = true; gLines.innerHTML = ""; gSat.innerHTML = ""; } kick(); }, sig);
  function onHit(hit: HTMLElement | SVGElement) {
    const d = hit.dataset; pickChip();
    if (d.br) { fan = null; st = { ...st, sel: d.br }; syncSelPaint(); card(); set(st); ctx.onSelect?.(d.br); return; }
    if (d.hub) { const hb = d.hub; if (nodeOf(hb)?.k !== "bridge") { const bs = bridgesOf(m, hb, t); if (bs.length === 1) { st = { ...st, sel: bs[0].id }; syncSelPaint(); card(); set(st); ctx.onSelect?.(bs[0].id); return; } fan = fan === hb ? null : hb; } pend = true; kick(); return; }
    if (d.sat) { pick(d.sat, true); return; }
    const id = d.id!;
    if (id.startsWith("G:")) {
      const k = workKey(id.slice(2)), w = st.wings[k];
      if (!w.items.length) { pend = true; kick(); return; }
      const on = !w.open;
      let s2 = openSide(st, k, on);
      if (on) {
        const focusId = focusOf(s2, k);
        if (focusId) s2 = { ...s2, sel: focusId };
        setUser(s2, "L");
      } else {
        const nextSel = s2.all ? (focusOf(s2, openWork(s2)) ?? focusOf(s2, openData(s2)) ?? null) : null;
        st = { ...s2, sel: nextSel };
        syncSelPaint();
        card();
        set(st);
        if (nextSel) ctx.onSelect?.(nextSel);
        else ctx.onDeselect?.();
      }
      paintBar();
      return;
    }
    if (isTop(id)) {
      let s2 = turnTop({ ...st, sel: id }, id);
      if (id !== st.top) s2 = want(s2, id, null, null);
      st = s2;
      syncSelPaint();
      card();
      set(s2);
      ctx.onSelect?.(id);
      return;
    }
    if (isSub(id)) {
      const k = dataKey(id), w = st.wings[k];
      if (!w.items.length) { st = { ...st, sel: id }; syncSelPaint(); card(); set(st); ctx.onSelect?.(id); return; }
      const on = !w.open, s2 = openSide(st, k, on);
      const nextSel = on ? (focusOf(s2, k) ?? id) : id;
      const next = { ...s2, sel: nextSel };
      st = next;
      paintBar();
      if (on) { card(); setUser(next, "D"); return; }
      syncSelPaint();
      card();
      set(next, null);
      ctx.onSelect?.(nextSel);
      return;
    }
    for (const [k, w] of Object.entries(st.wings)) { const i = w.items.indexOf(id); if (i >= 0 && w.open && k !== "B" && k !== "V") {
      fresh.delete(id);
      const next = { ...st, sel: id, ...(k.startsWith("L:") ? { actL: k } : { actD: k }), wings: { ...st.wings, [k]: { ...w, target: i } } };
      st = next;
      syncSelPaint();
      card();
      set(next, zoneOfKey(k));
      ctx.onSelect?.(id);
      return; } }
  }
  svg.addEventListener("pointerup", (e) => { ptrs.delete(e.pointerId); if (ptrs.size < 2 && pinch) { pinch = null; return; }
    const g = drag; drag = null;
    if (g && g.moved) {
      if (g.axis === "x" && root.classList.contains("dial-narrow")) { scrollToZone(nearestZone(scroller.scrollLeft || 0, scroller.scrollWidth || 0, scroller.clientWidth || 1)); return; }
      if (g.axis === "y" && g.k && g.k !== "B") { const w = st.wings[g.k]; setUser({ ...st, ...(g.k.startsWith("L:") ? { actL: g.k } : { actD: g.k }), wings: { ...st.wings, [g.k]: { ...w, target: Math.round(w.target) } } }, zoneOfKey(g.k)); }
      return;
    }
    const hit = (e.target as Element).closest?.(".it") as HTMLElement | null
      || (document.elementsFromPoint?.(e.clientX, e.clientY) || []).map((x) => x.closest?.(".it") as HTMLElement | null).find(Boolean) || null;
    if (!hit) { if (st.sel || detailOpen) { fan = null; st = { ...st, sel: null }; marks = new Set(); paint(); drawLines(); card(); save(); ctx.onDeselect?.(); } return; }
    onHit(hit); }, sig);
  svg.addEventListener("pointercancel", (e) => { ptrs.delete(e.pointerId); if (ptrs.size < 2) pinch = null; drag = null; }, sig);
  svg.addEventListener("dblclick", (e) => { const n = (e.target as Element).closest<SVGElement>("[data-id]"); const id = n?.dataset.id; if (id && !id.startsWith("G:")) ctx.onOpen?.(id); }, sig);
  svg.addEventListener("keydown", (e) => { const z = (e.target as Element).closest<SVGElement>(".zone"); if (!z) return;
    const k = z.dataset.z === "L" ? openWork(st) : z.dataset.z === "B" ? "B" : openData(st); if (!k) return;
    if (e.key === "Enter") { const id = st.sel || focusOf(st, k); if (id) ctx.onOpen?.(id); e.preventDefault(); return; }
    const mv = keyMove(e.key); if (!mv) return; e.preventDefault();
    if ("by" in mv) step(k, mv.by); else if (k !== "B") { pickChip(); setUser(jumpWing(st, k, mv.to), zoneOfKey(k)); } }, sig);
  svg.addEventListener("pointerover", (e) => { if (drag) return; const it = (e.target as Element).closest<SVGElement>(".it"); const id = it && (it.dataset.id || it.dataset.sat || it.dataset.br);
    const txt = id && !id.startsWith("G:") && (nodeOf(id)?.k === "bridge" || title(id).length > 16) ? title(id) : ""; if (!txt || !it) { tip.hidden = true; return; }
    tip.textContent = txt; const b = box.getBoundingClientRect(), r = it.getBoundingClientRect(); tip.hidden = false;
    tip.style.top = `${r.top - b.top - 32}px`; tip.style.left = `${Math.max(4, Math.min(b.width - tip.offsetWidth - 4, r.left - b.left - 20))}px`; }, sig);
  svg.addEventListener("pointerleave", () => { tip.hidden = true; }, sig);

  function refilter() {
    m = dialModel(shown());
    st = refreshDial(st, m, t);
    let selCleared = false;
    if (st.sel && !nodeOf(st.sel) && !m.classes.has(st.sel) && st.sel !== NO_TYPE) {
      st = { ...st, sel: null };
      selCleared = true;
    }
    build();
    paintBar();
    paintPop();
    notifyFilter();
    pend = true;
    kick();
    if (selCleared) ctx.onDeselect?.();
  }
  bar.addEventListener("click", (e) => { const el = e.target as Element;
    const h = el.closest<HTMLElement>("[data-hop]"); if (h) { toggleChoiceMenu(h, { label: C.hops, width: 1, cls: "dial-hop-menu", current: String(hops), choices: HOPS.map((x) => ({ value: String(x), label: C.hop(x) })),
      choose: (v) => { hops = Number(v) as Hops; paintBar(); save(); pend = true; kick(); } }); return; }
    if (el.closest("[data-infer]")) { infer = !infer; paintBar(); save(); pend = true; kick(); return; }
    if (el.closest("[data-news]")) { const nw = since?.newest || since?.fresh[0] || since?.ended[0]; if (nw) pick(nw, true); return; }
    const ex = el.closest<HTMLElement>("[data-expand]");
    if (ex) {
      const mode = ex.dataset.expand as ExpandMode;
      fan = null;
      const next = setExpandMode(st, m, mode);
      st = next;
      paintBar();
      syncSelPaint();
      card();
      set(next);
      if (next.sel) ctx.onSelect?.(next.sel);
      else ctx.onDeselect?.();
      return;
    }
    const clr = el.closest<HTMLElement>("[data-clear-filter]");
    if (clr) {
      const what = clr.dataset.clearFilter;
      if (what === "time" || what === "all") { t = setRange(t, null); timePreset = "all"; }
      if (what === "kinds" || what === "all") { koff = []; }
      if (what === "hops" || what === "all") { hops = 2; }
      if (what === "infer" || what === "all") { infer = false; }
      refilter();
      save();
    } }, sig);
  side.addEventListener("click", (e) => {
    const el = e.target as Element;
    if (el.closest("[data-sheet-close]")) { fan = null; st = { ...st, sel: null }; marks = new Set(); paint(); drawLines(); card(); save(); ctx.onDeselect?.(); return; }
    const b = el.closest<HTMLElement>("[data-open]");
    if (b) ctx.onOpen?.(b.dataset.open!);
  }, sig);

  function paintPop() {
    if (!popKind) return;
    pop.innerHTML = popKind === "time"
      ? `<div class="cmp-sec cmp-time">${timeHTML(all, popDays, koff, t.tsel, theme, pop.clientWidth || 520, timePreset)}</div>`
      : popKind === "filter"
        ? filterPopHTML(all, koff, t.tsel)
        : legendPopHTML(all, koff, t.tsel, theme);
  }
  const btnOf = (k: string) => tools.querySelector(`[data-pop="${k}"]`);
  function openPop(k: "time" | "filter" | "legend") { if (popKind === k) { closePop(); return; } popKind = k; pop.dataset.pop = k; pop.hidden = false;
    tools.querySelectorAll<HTMLElement>("[data-pop]").forEach((b) => b.setAttribute("aria-expanded", String(b.dataset.pop === k))); placePop(pop, btnOf(k)); paintPop(); if (k === "time") paintPop(); placePop(pop, btnOf(k)); }
  function closePop() { if (!popKind) return; popKind = null; pop.hidden = true; pop.innerHTML = ""; tools.querySelectorAll("[data-pop]").forEach((b) => b.setAttribute("aria-expanded", "false")); }
  tools.addEventListener("click", (e) => { const b = (e.target as Element).closest<HTMLElement>("[data-pop]"); if (b) openPop(b.dataset.pop as "time" | "filter" | "legend"); }, sig);
  pop.addEventListener("click", (e) => { const el = e.target as Element;
    if (el.closest("[data-cmp-reset]")) { koff = []; refilter(); return; }
    const kb = el.closest<HTMLElement>("[data-cmp-k]"); if (kb) { const k = kb.dataset.cmpK!; koff = koff.includes(k) ? koff.filter((x) => x !== k) : [...koff, k]; refilter(); return; }
    const rb = el.closest<HTMLElement>("[data-cmp-r]"); if (rb) { timePreset = rb.dataset.cmpR as TimePreset; t = setRange(t, rangeOf(popDays, timePreset)); refilter(); } }, sig);
  pop.addEventListener("pointerdown", (e) => { const bars = (e.target as Element).closest("[data-bars]"); if (!bars) return; pop.setPointerCapture?.(e.pointerId); timePreset = "custom"; t = barStart(t, popDays, barDay(e, bars, popDays.length)); paint(); }, sig);
  pop.addEventListener("pointermove", (e) => { if (t.bar == null) return; const bars = pop.querySelector("[data-bars]"); if (!bars) return; t = barMove(t, popDays, barDay(e, bars, popDays.length)); paint(); }, sig);
  pop.addEventListener("pointerup", () => { if (t.bar == null) return; t = barEnd(t); refilter(); }, sig);
  window.addEventListener("pointerdown", (e) => { if (popKind && !pop.contains(e.target as Node) && !tools.contains(e.target as Node)) closePop(); }, { capture: true, signal: ac.signal });
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && popKind) { e.stopImmediatePropagation(); closePop(); } }, { capture: true, signal: ac.signal });
  let lastObsW = scroller.clientWidth, lastObsH = scroller.clientHeight, lastFitH = 0, lastNarrow = (host.clientWidth || 1000) < 768;
  window.addEventListener("resize", () => { if (popKind) { placePop(pop, btnOf(popKind)); paintPop(); placePop(pop, btnOf(popKind)); } fit(); pend = true; kick(); }, sig);
  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => {
      const w = scroller.clientWidth, h = scroller.clientHeight;
      if (w === lastObsW && h === lastObsH) return;
      lastObsW = w; lastObsH = h;
      fit();
      const nowNarrow = root.classList.contains("dial-narrow");
      if (fitH !== lastFitH || nowNarrow !== lastNarrow) { lastFitH = fitH; lastNarrow = nowNarrow; pend = true; kick(); }
    });
    ro.observe(scroller);
    ac.signal.addEventListener("abort", () => ro.disconnect());
  }

  function fit() { root.classList.toggle("dial-narrow", (host.clientWidth || 1000) < 768); const w = box.getBoundingClientRect().width, h = scroller.clientHeight;
    fitH = w > 0 && h > 0 ? VBW * (h - 2) / w : 0;
    if (w) svg.style.setProperty("--fz", String(Math.min(1.25, Math.max(0.95, .8 * VBW / w)).toFixed(2))); }
  fit(); lastFitH = fitH; lastNarrow = root.classList.contains("dial-narrow");
  build(); paintBar(); layout(); paint(); card(); notifyFilter();
  let timer = restored ? 0 : window.setTimeout(() => { timer = 0; set(applyPending(open, m)); }, reduced() ? 0 : OPEN_DELAY);
  if (restored) snapNow(st);
  return {
    side, detailSlot, setDetailOpen, tools,
    focus: (id) => {
      if (id === null) {
        if (timer) { window.clearTimeout(timer); timer = 0; }
        if (st.sel !== null) {
          if (raf) { cancelAnimationFrame(raf); raf = 0; }
          moving = false; pend = false; user = null; userDirty = false;
          fan = null; st = { ...st, sel: null }; marks = new Set();
          paint(); drawLines(); card(); save();
        }
        return;
      }
      if (nodeOf(id) || m.classes.has(id) || id === NO_TYPE) pick(id);
    },
    has: (id) => !!nodeOf(id) || m.classes.has(id) || id === NO_TYPE,
    titleOf: (id) => title(id),
    centre: () => st.sel || "",
    colour: (domain) => topicTint(domain, theme),
    retheme: () => { theme = themeMode(); build(); paint(); drawLines(); card(); paintPop(); },
    destroy: () => { window.clearTimeout(timer); save(); if (raf) cancelAnimationFrame(raf); ac.abort(); host.innerHTML = ""; side.remove(); tools.remove(); pop.remove(); ctx.onDestroy?.(); },
  };
}
