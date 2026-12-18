import type { GraphNode, GraphEdge } from "./api";

type CachedGraph = { executed: boolean; nodes?: GraphNode[]; edges?: GraphEdge[];
  topicEdges?: GraphEdge[] };
type ViewBookmark = { domains: string[] };
export type Entry = { revision: string; raw: string; size: number; expires: number };
export type RetainedSnapshot = { session: string; revision: string; entries: [string, Entry][] };

export class ViewSessionCache {
  private entries = new Map<string, Entry>();
  private session = "";
  private revision = "";
  private bookmark: string | undefined;
  private bookmarkExpires = 0;
  private epoch = 0;
  constructor(private maxBytes = 32 * 1024 * 1024, private maxEntries = 4,
    private ttl = 300_000, private clock = () => Date.now()) {}
  get generation() { return this.epoch; }
  get count() { this.prune(); return this.entries.size; }
  get hasBookmark() { this.prune(); return !!this.bookmark; }
  get bytes() { return [...this.entries.values()].reduce((n, e) => n + e.size, (this.bookmark?.length || 0) * 2); }
  private purgeListeners: (() => void)[] = [];
  clear(): void {
    this.entries.clear(); this.session = ""; this.revision = ""; this.bookmark = undefined; ++this.epoch;
  }
  purge(): void { this.clear(); for (const fn of this.purgeListeners) fn(); }
  onPurge(fn: () => void): void { this.purgeListeners.push(fn); }
  snapshot(): RetainedSnapshot | undefined {
    this.prune();
    if (!this.session || !this.revision || !this.entries.size) return;
    return { session: this.session, revision: this.revision,
      entries: [...this.entries].filter(([, e]) => e.revision === this.revision) };
  }
  restore(session: string, revision: string, entries: [string, Entry][], expires: number): number {
    if (!session || !revision) return 0;
    this.activate(session, revision);
    if (this.entries.size) return 0;
    let n = 0;
    for (const [key, e] of entries) {
      if (e.revision !== revision || key.length > 16_384 || this.entries.size >= this.maxEntries) continue;
      if (this.bytes + e.size > this.maxBytes) continue;
      this.entries.set(key, { ...e, expires: Math.min(expires, this.clock() + this.ttl) }); n++;
    }
    return n;
  }
  activate(session: string, revision: string): number {
    if (session !== this.session) { this.clear(); this.session = session; }
    if (revision !== this.revision) { this.entries.clear(); this.revision = revision; ++this.epoch; }
    return this.epoch;
  }
  private prune() {
    for (const [key, e] of this.entries) if (e.expires <= this.clock()) this.entries.delete(key);
    if (this.bookmarkExpires <= this.clock()) this.bookmark = undefined;
  }
  private current(session: string, revision: string) {
    this.prune(); return !!session && !!revision && session === this.session && revision === this.revision;
  }
  get(session: string, key: string, revision: string): CachedGraph | undefined {
    if (!this.current(session, revision)) return;
    const e = this.entries.get(key); if (!e) return;
    this.entries.delete(key); this.entries.set(key, e);
    return JSON.parse(e.raw);
  }
  put(session: string, key: string, revision: string, graph: CachedGraph, generation: number): boolean {
    if (!this.current(session, revision) || generation !== this.epoch || !graph.executed
        || !Array.isArray(graph.nodes) || !Array.isArray(graph.edges)) return false;
    const raw = JSON.stringify(graph);
    const size = (raw.length + key.length + session.length) * 2 + 1024;
    if (size + (this.bookmark?.length || 0) * 2 > this.maxBytes || key.length > 16_384) return false;
    this.entries.delete(key);
    while (this.entries.size && (this.entries.size >= this.maxEntries || this.bytes + size > this.maxBytes))
      this.entries.delete(this.entries.keys().next().value!);
    this.entries.set(key, { revision, raw, size, expires: this.clock() + this.ttl });
    return true;
  }
  remember(session: string, key: string, revision: string, domains: string[]) {
    if (!this.current(session, revision) || !this.entries.has(key)) return;
    const bookmark = JSON.stringify({ domains });
    if (bookmark.length > 8192) return;
    if (this.bytes + (bookmark.length - (this.bookmark?.length || 0)) * 2 > this.maxBytes) return;
    this.bookmark = bookmark; this.bookmarkExpires = this.clock() + this.ttl;
  }
  last(session: string): ViewBookmark | undefined {
    this.prune();
    return session === this.session && this.bookmark ? JSON.parse(this.bookmark) : undefined;
  }
}

export const viewSessionCache = new ViewSessionCache();
if (typeof window !== "undefined") {
  for (const event of ["vinc:write", "pagehide"])
    window.addEventListener(event, () => viewSessionCache.clear());
  window.addEventListener("vinc:signin-required", () => viewSessionCache.purge());
  window.addEventListener("storage", event => {
    if (event.key === "vinc.team") viewSessionCache.clear();
    else if (!event.key || /^vinc\.(owner|mode|sidecar\.|account|site\.signedin)/.test(event.key)) viewSessionCache.purge();
  });
}
