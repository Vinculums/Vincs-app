import { viewSessionCache, type Entry, type RetainedSnapshot } from "./view-session-cache";

export const TTL_MS = 15 * 60_000;
const MAX_RECORDS = 4;
const MAX_BYTES = 32 * 1024 * 1024;

type RetainedRecord = { id: string; who: string; revision: string; expires: number;
  bytes: number; entries: [string, Entry][] };

interface RetainedBackend {
  get(id: string): Promise<RetainedRecord | undefined>;
  put(record: RetainedRecord): Promise<void>;
  delete(id: string): Promise<void>;
  all(): Promise<RetainedRecord[]>;
  clear(): Promise<void>;
  exists(): Promise<boolean>;
}

const DB = "vinc-view-retained", STORE = "records";

function idbBackend(factory: IDBFactory | undefined = typeof indexedDB === "undefined" ? undefined : indexedDB): RetainedBackend | null {
  if (!factory) return null;
  let opening: Promise<IDBDatabase> | undefined;
  const open = () => opening ||= new Promise<IDBDatabase>((resolve, reject) => {
    const req = factory.open(DB, 1);
    req.onupgradeneeded = () => { req.result.createObjectStore(STORE, { keyPath: "id" }); };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => { opening = undefined; reject(req.error); };
    req.onblocked = () => { opening = undefined; reject(new Error("blocked")); };
  });
  const run = async <T>(mode: IDBTransactionMode, f: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> => {
    const db = await open();
    return new Promise<T>((resolve, reject) => {
      const tx = db.transaction(STORE, mode), req = f(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = () => reject(tx.error); tx.onabort = () => reject(tx.error);
    });
  };
  return {
    get: id => run("readonly", s => s.get(id) as IDBRequest<RetainedRecord | undefined>),
    put: async record => { await run("readwrite", s => s.put(record)); },
    delete: async id => { await run("readwrite", s => s.delete(id)); },
    all: () => run("readonly", s => s.getAll() as IDBRequest<RetainedRecord[]>),
    clear: async () => { await run("readwrite", s => s.clear()); },
    exists: async () => {
      const list = (factory as IDBFactory & { databases?: () => Promise<{ name?: string }[]> }).databases;
      if (typeof list !== "function") return true;
      try { return (await list.call(factory)).some(d => d.name === DB); } catch { return true; }
    },
  };
}

async function sessionId(session: string): Promise<string> {
  const bytes = new TextEncoder().encode(session);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, "0")).join("");
}

interface RetainedMark {
  get(): number; set(until: number): void; clear(): void;
  purgedAt(): number; markPurged(at: number): void;
}
const MARK_KEY = "vinc.view.retained.until", PURGED_KEY = "vinc.view.retained.purged";
export const storageMark: RetainedMark = {
  get() { try { return Number(localStorage.getItem(MARK_KEY)) || 0; } catch { return 0; } },
  set(until) { try { localStorage.setItem(MARK_KEY, String(until)); } catch {} }, // catch-allow: localStorage unavailable or quota exceeded
  clear() { try { localStorage.removeItem(MARK_KEY); } catch {} }, // catch-allow: localStorage unavailable in restricted context
  purgedAt() { try { return Number(localStorage.getItem(PURGED_KEY)) || 0; } catch { return 0; } },
  markPurged(at) { try { localStorage.setItem(PURGED_KEY, String(at)); } catch {} }, // catch-allow: localStorage unavailable or quota exceeded
};

async function identityId(session: string, hash: (s: string) => Promise<string> = sessionId): Promise<string> {
  try {
    const [scope, identity] = JSON.parse(session) as [unknown, unknown];
    let secret: unknown;
    try { secret = JSON.parse(String(scope))?.[6]; } catch { secret = undefined; }
    const basis = typeof secret === "string" && secret ? secret : identity;
    return typeof basis === "string" && basis ? await hash("login:" + basis) : "";
  } catch { return ""; }
}

export class RetainedViews {
  constructor(private backend: RetainedBackend | null, private clock = () => Date.now(),
    private ttl = TTL_MS, private maxRecords = MAX_RECORDS, private maxBytes = MAX_BYTES,
    private hash: (session: string) => Promise<string> = sessionId,
    private mark: RetainedMark = storageMark) {}

  private async live(): Promise<RetainedRecord[]> {
    if (!this.backend) return [];
    const now = this.clock(), rows = await this.backend.all();
    const stale = rows.filter(r => r.expires <= now);
    await Promise.all(stale.map(r => this.backend!.delete(r.id)));
    return rows.filter(r => r.expires > now);
  }

  has(): boolean {
    return !!this.backend && this.mark.get() > this.clock();
  }

  async save(snapshot: RetainedSnapshot): Promise<boolean> {
    if (!this.backend || !snapshot.entries.length) return false;
    try {
      const id = await this.hash(snapshot.session);
      const who = await identityId(snapshot.session, this.hash);
      if (!who) return false;
      const bytes = snapshot.entries.reduce((n, [, e]) => n + e.size, 0);
      if (bytes > this.maxBytes) return false;
      const started = this.clock();
      const expires = started + this.ttl;
      const others = (await this.live()).filter(r => r.id !== id).sort((a, b) => b.expires - a.expires);
      let kept = bytes;
      const keep: RetainedRecord[] = [];
      for (const r of others) {
        if (keep.length + 1 >= this.maxRecords || kept + r.bytes > this.maxBytes) {
          await this.backend.delete(r.id); continue;
        }
        keep.push(r); kept += r.bytes;
      }
      this.mark.set(Math.max(expires, ...keep.map(r => r.expires)));
      await this.backend.put({ id, who, revision: snapshot.revision, expires, bytes, entries: snapshot.entries });
      if (this.mark.purgedAt() >= started) { await this.backend.delete(id); return false; }
      return true;
    } catch { return false; }
  }

  async take(session: string, revision: string): Promise<{ entries: [string, Entry][]; expires: number } | null> {
    if (!this.backend || !session || !revision) return null;
    try {
      const id = await this.hash(session);
      const who = await identityId(session, this.hash);
      for (const other of await this.live()) {
        if (other.who !== who) await this.backend.delete(other.id);
      }
      const record = await this.backend.get(id);
      if (!record) return null;
      await this.backend.delete(id);
      if (record.expires <= this.clock() || record.revision !== revision) return null;
      return { entries: record.entries, expires: record.expires };
    } catch { return null; }
  }

  async clear(): Promise<void> {
    this.mark.markPurged(this.clock());
    this.mark.clear();
    try { await this.backend?.clear(); } catch {} // catch-allow: IndexedDB unavailable during cache purge
  }

  async sweep(): Promise<void> {
    if (!this.backend || this.mark.get() > this.clock()) return;
    try {
      if (!(await this.backend.exists())) return;
      await this.backend.clear();
    } catch {} // catch-allow: IndexedDB unavailable during cache sweep
    this.mark.clear();
  }
}

export const retainedViews = new RetainedViews(idbBackend());
viewSessionCache.onPurge(() => { void retainedViews.clear(); });
void retainedViews.sweep();

export async function retainBeforeSwitch(limitMs = 2000): Promise<boolean> {
  const snapshot = viewSessionCache.snapshot();
  if (!snapshot) return false;
  const done = retainedViews.save(snapshot);
  const timer = new Promise<boolean>(resolve => setTimeout(() => resolve(false), limitMs));
  return Promise.race([done, timer]);
}

export async function restoreRetained(session: string, revision: string): Promise<number> {
  const taken = await retainedViews.take(session, revision);
  if (!taken) return 0;
  return viewSessionCache.restore(session, revision, taken.entries, taken.expires);
}
