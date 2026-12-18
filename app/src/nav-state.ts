import { formatViewUrl, parseViewUrl } from "./view-url";

export type Panel = "none" | "detail" | "edge" | { doc: string };
export type NavState = { scope: string | null; focus: string | null; panel: Panel };

export const HOME: NavState = { scope: null, focus: null, panel: "none" };

export const scopeDomains = (scope: string | null): string[] => (scope ? scope.split(",").filter(Boolean) : []);
export const scopeOf = (domains: readonly string[]): string | null => {
  const list = domains.filter(Boolean);
  return list.length ? list.join(",") : null;
};
const under = (domain: string, root: string) => domain === root || domain.startsWith(root.replace(/\/+$/, "") + "/");
export const inScope = (scope: string | null, domain: string | undefined): boolean =>
  scope === null || scopeDomains(scope).some((d) => under(domain || "", d));
const touches = (scope: string | null, topic: string): boolean =>
  scope === null || topic === "" || scopeDomains(scope).some((d) => under(topic, d) || under(d, topic));

export const panelKey = (p: Panel): string => (typeof p === "object" ? `doc:${p.doc}` : p);
export const sameState = (a: NavState, b: NavState): boolean =>
  a.scope === b.scope && a.focus === b.focus && panelKey(a.panel) === panelKey(b.panel);

export function urlOf(s: NavState): string {
  const domains = scopeDomains(s.scope);
  const scoped = domains.length ? { domains } : {};
  if (typeof s.panel === "object")
    return formatViewUrl(s.focus ? { kind: "read", id: s.focus, doc: s.panel.doc, ...scoped }
      : { kind: "doc", id: s.panel.doc, ...scoped });
  if (s.focus) return formatViewUrl({ kind: "node", id: s.focus, ...scoped });
  return formatViewUrl(domains.length ? { kind: "domains", domains } : { kind: "all" });
}

export type Mode = "docs" | "graph";
export type Sel =
  | { kind: "all" }
  | { kind: "topic"; topic: string }
  | { kind: "node"; id: string; topic?: string }
  | { kind: "doc"; doc: string; node?: string; topic?: string };
export const ALL: Sel = { kind: "all" };

export const topicOf = (scope: string | null): string => (scope && !scope.includes(",") ? scope : "");

export function selOf(s: NavState): Sel {
  const topic = s.scope ? { topic: s.scope } : {};
  if (typeof s.panel === "object") return { kind: "doc", doc: s.panel.doc, ...(s.focus ? { node: s.focus } : {}), ...topic };
  if (s.focus) return { kind: "node", id: s.focus, ...topic };
  return s.scope ? { kind: "topic", topic: s.scope } : ALL;
}

export function stateFor(sel: Sel): NavState {
  if (sel.kind === "topic") return { ...HOME, scope: sel.topic || null };
  if (sel.kind === "node") return { scope: sel.topic || null, focus: sel.id, panel: "none" };
  if (sel.kind === "doc") return { scope: sel.topic || null, focus: sel.node || null, panel: { doc: sel.doc } };
  return HOME;
}

const seg = encodeURIComponent;

export function hashFor(mode: Mode, sel: Sel): string {
  if (mode === "graph") return urlOf(stateFor(sel));
  if (sel.kind === "doc") return `#home/doc/${seg(sel.doc)}`;
  if (sel.kind === "node") return `#home/node/${seg(sel.id)}`;
  if (sel.kind === "topic" && topicOf(sel.topic)) return `#home/topic/${seg(sel.topic)}`;
  return "#home";
}

export function modeOf(hash: string): Mode | "agents" | null {
  if (/^#view(\/|$)/.test(hash)) return "graph";
  if (/^#home\/(agents|types)(\/|$)/.test(hash)) return "agents";
  if (hash === "" || hash === "#" || /^#home(\/|$)/.test(hash)) return "docs";
  return null;
}

export function selFromHash(hash: string): Sel | null {
  const m = modeOf(hash);
  if (m === "graph") return selOf(stateOf(hash));
  if (m !== "docs") return null;
  const parts = hash.replace(/^#/, "").split("/");
  let arg = "";
  try { arg = decodeURIComponent(parts.slice(2).join("/")); } catch { return ALL; }
  if (parts[1] === "topic" && arg) return { kind: "topic", topic: arg };
  if (parts[1] === "node" && arg) return { kind: "node", id: arg };
  if (parts[1] === "doc" && arg) return { kind: "doc", doc: arg };
  return parts[1] === "new" ? null : ALL;
}

export function stateOf(hash: string, bookmark?: string[]): NavState {
  const { sel } = parseViewUrl(hash);
  const scoped = (domains?: string[]) => scopeOf(domains || []);
  if (sel.kind === "domains") {
    const wide = sel.domains.some((d) => d === "compare" || d.startsWith("compare/"));
    return { ...HOME, scope: wide ? null : scoped(sel.domains) };
  }
  if (sel.kind === "node") {
    if (sel.id.startsWith("domain:")) return { ...HOME, scope: sel.id.slice(7) || null };
    return { scope: scoped(sel.domains), focus: sel.id, panel: "none" };
  }
  if (sel.kind === "doc") return { scope: scoped(sel.domains), focus: null, panel: { doc: sel.id } };
  if (sel.kind === "read")
    return { scope: scoped(sel.domains), focus: sel.id, panel: sel.doc ? { doc: sel.doc } : "detail" };
  return bookmark?.length && hash === "#view" ? { ...HOME, scope: scopeOf(bookmark) } : HOME;
}

export type NodeVia = "canvas-node" | "side-link" | "card-link" | "node-item" | "reader-chip" | "edge-end"
  | "search" | "lnb-node" | "pane-node";
export type Entry =
  | { via: NodeVia; id: string; domain?: string; bridge?: boolean; open?: boolean }
  | { via: "canvas-open"; id: string; domain?: string; bridge?: boolean }
  | { via: "canvas-hub"; topic: string }
  | { via: "topic-open"; topic: string }
  | { via: "lnb-topic" | "crumb" | "topic-link"; topic: string | null }
  | { via: "edge" }
  | { via: "reader"; doc: string; node?: string; domain?: string }
  | { via: "panel-open" }
  | { via: "panel-close" }
  | { via: "clear" }
  | { via: "address"; hash: string; bookmark?: string[] };

export type Plan = { next: NavState; push: boolean; card: boolean; centre: boolean } | { local: true } | null;

const NODE_VIAS: readonly string[] = ["canvas-node", "side-link", "card-link", "node-item", "reader-chip", "edge-end",
  "search", "lnb-node", "pane-node", "canvas-open"];

export const isNodeEntry = (e: Entry): e is Extract<Entry, { id: string }> => NODE_VIAS.includes(e.via);

export function needsDomain(e: Entry): boolean {
  if (e.via === "reader") return !!e.node && e.domain === undefined;
  return isNodeEntry(e) && !e.bridge && e.domain === undefined;
}

export const lnbEntry = (id: string): Entry =>
  id.startsWith("topic:") ? { via: "lnb-topic", topic: id.slice(6) || null } : { via: "lnb-node", id };

const CARD_VIAS: readonly string[] = ["card-link", "search"];

function scopeFor(prev: NavState, domain: string | undefined, bridge?: boolean): string | null {
  if (prev.scope === null || bridge || domain === undefined) return prev.scope;
  return inScope(prev.scope, domain) ? prev.scope : domain || null;
}

const follow = (prev: NavState): Panel => (prev.panel === "none" ? "none" : "detail");
const moved = (prev: NavState, next: NavState): boolean => prev.scope !== next.scope || prev.focus !== next.focus;

export function plan(prev: NavState, e: Entry): Plan {
  switch (e.via) {
    case "canvas-hub": {
      if (touches(prev.scope, e.topic)) return { local: true };
      const next: NavState = { scope: e.topic || null, focus: null, panel: follow(prev) };
      return { next, push: true, card: false, centre: true };
    }
    case "canvas-open": {
      const next: NavState = { scope: scopeFor(prev, e.domain, e.bridge), focus: e.id, panel: "detail" };
      return { next, push: moved(prev, next), card: false, centre: true };
    }
    case "topic-open": {
      const next: NavState = { scope: e.topic || null, focus: null, panel: e.topic ? "detail" : "none" };
      return { next, push: moved(prev, next), card: false, centre: true };
    }
    case "lnb-topic": case "crumb": {
      const next: NavState = { scope: e.topic || null, focus: null, panel: "none" };
      return { next, push: moved(prev, next), card: false, centre: true };
    }
    case "topic-link": {
      const next: NavState = { scope: e.topic || null, focus: null, panel: e.topic ? "detail" : "none" };
      return { next, push: moved(prev, next), card: false, centre: true };
    }
    case "edge": return { next: { ...prev, panel: "edge" }, push: false, card: false, centre: false };
    case "panel-open": return { next: { ...prev, panel: "detail" }, push: false, card: false, centre: false };
    case "panel-close": return { next: { ...prev, panel: "none" }, push: false, card: false, centre: false };
    case "clear": {
      const panel: Panel = prev.panel === "detail" || prev.panel === "edge" ? "none" : prev.panel;
      return { next: { ...prev, focus: null, panel }, push: prev.focus !== null, card: false, centre: true };
    }
    case "reader": {
      const next: NavState = { scope: e.node ? scopeFor(prev, e.domain) : prev.scope,
        focus: e.node ?? prev.focus, panel: { doc: e.doc } };
      return { next, push: !sameState(prev, next), card: false, centre: true };
    }
    case "address": {
      const parsed = stateOf(e.hash, e.bookmark);
      const panel: Panel = typeof parsed.panel === "object" ? parsed.panel
        : parsed.panel === "detail" || prev.panel === "none" ? parsed.panel
        : parsed.focus ? "detail" : "none";
      return { next: { ...parsed, panel }, push: false, card: panel === "none" && parsed.focus !== null, centre: true };
    }
    default: {
      const next: NavState = { scope: scopeFor(prev, e.domain, e.bridge), focus: e.id,
        panel: e.open ? "detail" : follow(prev) };
      return { next, push: moved(prev, next), card: CARD_VIAS.includes(e.via) && !e.open, centre: true };
    }
  }
}

export type EscapeStep = { next: NavState; push: boolean } | { card: true } | null;

export function escapeStep(prev: NavState, cardOpen: boolean): EscapeStep {
  if (prev.panel !== "none") return { next: { ...prev, panel: "none" }, push: false };
  if (cardOpen) return { card: true };
  if (prev.focus !== null) return { next: { ...prev, focus: null }, push: true };
  return null;
}

export type LoadResult = "ok" | "failed" | "stale";

export interface NavHost {
  domainOf(id: string): string | undefined;
  fetchDomain(id: string): Promise<string | undefined>;
  cardOpen(): boolean;
  pick(id: string): boolean;
  load(scope: string | null, current: () => boolean): Promise<LoadResult>;
  cancelLoad(): void;
  centre(next: NavState, prev: NavState, fresh: boolean): void;
  chip(next: NavState): void;
  row(next: NavState): void;
  panel(next: NavState, prev: NavState, meta: { fresh: boolean; card: boolean }): void;
  title(next: NavState): void;
}

let state: NavState = HOME;
let mode: Mode = "docs";
let last: Sel = ALL;

export const navMode = (): Mode => mode;
export const lastSel = (): Sel => last;

export function noteSurface(hash: string): void {
  const m = modeOf(hash);
  if (m === "docs" || m === "graph") mode = m;
}

function remember(): void {
  const m = modeOf(location.hash);
  if (m === "docs" || m === "graph") { mode = m; last = selOf(state); }
}

export function enterDocs(next: NavState): void {
  state = next;
  remember();
}

const watchers = new Set<() => void>();
export function onNavCommit(fn: () => void): () => void {
  watchers.add(fn);
  return () => { watchers.delete(fn); };
}
const told = (): void => { for (const fn of [...watchers]) fn(); };

export function commitDocs(next: NavState, push = true): void {
  state = next;
  writeUrl(hashFor("docs", selOf(next)), push);
  remember();
  told();
}

export function switchHashFor(target: Mode, sel: Sel): string {
  if (target === "graph" && sel.kind === "doc") {
    const id = sel.node || (sel.doc.startsWith("concept:doc.") ? sel.doc : `concept:doc.${sel.doc}`);
    return hashFor("graph", { kind: "node", id, ...(sel.topic ? { topic: sel.topic } : {}) });
  }
  if (target === "docs" && sel.kind === "node" && sel.id.startsWith("concept:doc.")) {
    return hashFor("docs", { kind: "doc", doc: sel.id.slice("concept:doc.".length) });
  }
  return hashFor(target, sel);
}

export function switchHash(target: Mode): string {
  return switchHashFor(target, selOf(state));
}
let host: NavHost | null = null;
let loadedScope: string | null | undefined;
let loading = false;
let seq = 0;
let goSeq = 0;

export const navState = (): NavState => state;
export const navLoading = (): boolean => loading;
export const seedNav = (next: NavState): void => { state = next; };
export const markLoaded = (scope: string | null | undefined): void => { loadedScope = scope; };

export function setNavHost(next: NavHost | null): void {
  ++seq;
  ++goSeq;
  host = next;
  loadedScope = undefined;
  loading = false;
}

const depthOf = (): number => Number((history.state as { vinc?: number } | null)?.vinc) || 0;
export const canGoBack = (): boolean => depthOf() > 0;
export function goBack(): boolean {
  if (!canGoBack()) return false;
  history.back();
  return true;
}

export function writeUrl(url: string, push: boolean): void {
  if (location.hash === url) return;
  if (push) history.pushState({ vinc: depthOf() + 1 }, "", url);
  else history.replaceState({ vinc: depthOf() }, "", url);
}

export async function commit(next: NavState, opts: { push?: boolean; card?: boolean; centre?: boolean } = {}): Promise<boolean> {
  const prev = state;
  const mine = ++seq;
  state = next;
  const h = host;
  if (!h) { location.hash = urlOf(next); return true; }
  const current = () => mine === seq && host === h;
  let fresh = false;
  let drawn = true;
  if (loadedScope !== next.scope) {
    loading = true;
    const res = await h.load(next.scope, current);
    if (mine === seq) loading = false;
    if (!current() || res === "stale") return false;
    if (res === "ok") { loadedScope = next.scope; fresh = true; } else { loadedScope = undefined; drawn = false; }
  } else if (loading) {
    loading = false;
    h.cancelLoad();
  }
  if (drawn) h.centre(next, prev, fresh || !!opts.centre);
  h.chip(next);
  if (drawn) { h.row(next); h.panel(next, prev, { fresh, card: !!opts.card }); }
  writeUrl(urlOf(next), !!opts.push);
  remember();
  h.title(next);
  told();
  return true;
}

export async function go(entry: Entry): Promise<boolean> {
  const mine = ++goSeq;
  const h = host;
  let e = entry;
  if (h && needsDomain(e)) {
    const id = e.via === "reader" ? e.node! : (e as { id: string }).id;
    const known = h.domainOf(id);
    if (known !== undefined) e = { ...e, domain: known } as Entry;
    else {
      const fetched = await h.fetchDomain(id);
      if (mine !== goSeq || host !== h) return false;
      e = { ...e, domain: fetched } as Entry;
    }
  }
  if (h && isNodeEntry(e) && h.pick(e.id)) return true;
  const p = plan(state, e);
  if (!p) return false;
  if ("local" in p) return true;
  return commit(p.next, { push: p.push, card: p.card, centre: p.centre });
}

export function appliedInPlace(surface: string, active: string | undefined, hash: string,
                               apply: ((hash: string) => boolean) | undefined): boolean {
  return surface === "view" && active === "view" && /^#view(\/|$)/.test(hash) && !!apply && apply(hash);
}
