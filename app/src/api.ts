import { viewSessionCache } from "./view-session-cache";
import { chunkPack, type StageCounts } from "./packchunks";
import { noteMe } from "./self-hosted";
import { ApiError } from "./api-error";
import { addLanding, addPreview, chunkOperationId, emptyLanding, emptyPreview, packNodeIds, previewRequests,
         splitForPreview, type ImportMode, type ImportPreview } from "./import-plan";
import type { DataMode, Scope, SearchOptions, StorageLocation, StorageConfig, FolderCheck, ConnectionCheck, DatabaseConnect, TimeBasis, GraphEdge, TopicDescription, NodeContext, NavTreeRes, PackProgress, DeleteGuard, ConventionsPolicy, ConversionCheck, ConversionRun, SuggestTies } from "./api-types";
export type { DataMode, Scope, SearchOptions, StorageLocation, StorageConfig, FolderCheck, ConnectionCheck, DatabaseConnect, TimeBasis, GraphNode, GraphEdge, NodeLinks, TopicDescription, TopicDetail, NodeContext, NavNode, NavGroup, NavTreeRes, PackProgress, DeleteGuard, ConventionsPolicy, ConversionCheck, ConversionRun, SuggestTies, TieSuggestion } from "./api-types";
export { ApiError } from "./api-error";
import { cfg, WEB, dataMode, accountMode, shellInvoke, messageOf, logError, accountTag, bindSpaceToAccount } from "./api-config";
export { cfg, IN_SHELL, WEB, dataMode, accountMode, remote, shellInvoke, messageOf, logError, accountTag, bindSpaceToAccount,
         onSpaceChangedElsewhere } from "./api-config";
import { isCommunitySpace } from "./api-space";
export { canAdminHere, canWriteHere, teamsApi, communitiesApi, isCommunitySpace, spaceName, spaceKey, writeSpaceToAddress, adoptSpaceFromAddress } from "./api-space";
export type { SpaceAdoption } from "./api-space";
import { CSRF_COOKIE, csrfToken, webFetch, sidecarOnly, accountCall, call, searchCall, localCall } from "./api-transport";
export { hasTeamCredential, bindTeamCredential, forgetMemberKey } from "./api-transport";

declare const __APP_VERSION__: string;
declare const __BUILD_SHA__: string;
const APP_V = typeof __APP_VERSION__ === "string" ? __APP_VERSION__ : "dev";
const BUILD_SHA = typeof __BUILD_SHA__ === "string" ? __BUILD_SHA__ : "";
export const buildId = BUILD_SHA ? `${APP_V}+${BUILD_SHA}` : APP_V;
export let sidecarDiag = "(connectSidecar not run)";

export async function connectSidecar(): Promise<void> {
  const invoke = await shellInvoke();
  if (!invoke) {
    sidecarDiag = "not in shell (browser dev, web Vinc): sidecar connect skipped";
    return;
  }
  try {
    const c = await invoke("sidecar_conn") as { port?: number; token?: string };
    if (c?.port) cfg.base = `http://127.0.0.1:${c.port}`;
    if (c?.token) cfg.token = c.token;
    sidecarDiag = `v${buildId} conn.port=${c?.port ?? "?"} base=${cfg.base} `
      + `token=${c?.token ? c.token.length + "ch" : "MISSING"}`;
  } catch (e: any) {
    sidecarDiag = `invoke sidecar_conn threw: ${messageOf(e)}`;
  }
  if (await waitForSidecar(48)) return;
  let why = "";
  try { why = await invoke("sidecar_status") as string; } catch (e: any) { why = `sidecar_status failed: ${messageOf(e)}`; }
  sidecarDiag += ` · health TIMEOUT · sidecar[${why}]`;
}

export async function ensureSidecar(): Promise<boolean> {
  const invoke = await shellInvoke();
  if (!invoke) return true;
  if (await waitForSidecar(4)) return true;
  const alive = await invoke("sidecar_alive").then(Boolean).catch(() => true);
  if (!alive) {
    try { await invoke("sidecar_restart"); } catch { return false; }
  }
  return waitForSidecar(240);
}

async function waitForSidecar(tries: number): Promise<boolean> {
  const deadline = performance.now() + tries * 250;
  while (performance.now() < deadline) {
    try {
      const signal = AbortSignal.timeout(Math.max(1, Math.ceil(deadline - performance.now())));
      const headers = cfg.token ? { Authorization: `Bearer ${cfg.token}` } : undefined;
      const res = await fetch(new URL("/health?live=1", cfg.base), { signal, headers });
      if (res.ok) {
        const h = await res.json().catch(() => ({} as any));
        if (signal.aborted || performance.now() >= deadline) return false;
        sidecarDiag += h?.status === "degraded"
          ? ` · health DEGRADED[${h.provision_error || h.error || "?"}]`
          : " · health ok";
        if (h?.migrating) startIndexWatch();
        return true;
      }
    } catch {} // catch-allow: health poll retries until sidecar responds
    const remaining = deadline - performance.now();
    if (remaining > 0) await sleep(Math.min(250, remaining));
  }
  return false;
}

let migrating = false;
const ROLE_BATCH = 9;

export function indexMigrating(): boolean {
  return migrating;
}

function startIndexWatch(): void {
  if (migrating) return;
  migrating = true;
  dispatchEvent(new CustomEvent("vinc:index-migrating"));
  const tick = async () => {
    let still = true;
    try {
      const headers = cfg.token ? { Authorization: `Bearer ${cfg.token}` } : undefined;
      const res = await fetch(new URL("/health", cfg.base), { headers });
      if (res.ok) still = Boolean((await res.json().catch(() => ({} as any)))?.migrating);
    } catch {} // catch-allow: migration health poll retries on transient error
    if (still) {
      setTimeout(tick, 2000);
      return;
    }
    migrating = false;
    dispatchEvent(new CustomEvent("vinc:index-ready"));
  };
  setTimeout(tick, 2000);
}


export async function localStoreHasData(): Promise<boolean> {
  const owner = "tenant:local";
  try {
    const d = await localCall("/domains", { owner });
    if ((d?.rows || []).length) return true;
    const docs = await localCall("/docs", { owner, limit: 1, detail: "summary" });
    return Number(docs?.total_count ?? (docs?.docs || []).length) > 0;
  } catch (e: any) {
    return !e?.storeDown;
  }
}

export async function decideDataMode(): Promise<DataMode | "ask"> {
  const conf = await storage.config().catch(() => null);
  const saved = conf?.mode;
  if (conf?.mode_chosen && (saved === "account" || saved === "local")) {
    dataMode.set(saved);
    return saved;
  }
  if (!conf) {
    const held = dataMode.get();
    const next: DataMode = held ?? ((await localStoreHasData()) ? "local" : "account");
    dataMode.set(next);
    return next;
  }
  if (await localStoreHasData()) return "ask";
  dataMode.set("account");
  if (saved !== "account") await storage.setConfig({ mode: "account" }).catch((e) => logError("api.storage-config", e));
  return "account";
}

export const storage = {
  config: (): Promise<StorageConfig> => localCall("/config"),
  inspect: (path: string): Promise<FolderCheck> => localCall("/config/inspect", { path }),
  inspectDatabase: (body: DatabaseConnect): Promise<ConnectionCheck> =>
    localCall("/config/inspect-database", undefined, body),
  move: async (body: { to: StorageLocation; password?: string; accept_risk?: boolean;
                       from?: "account"; token?: string; base?: string; owner?: string }): Promise<any> => {
    try { return await localCall("/config/move", undefined, body); }
    catch (e: any) {
      const m = /^(400|409) (.*)$/s.exec(messageOf(e, ""));
      if (m) { try { return { status: Number(m[1]), ...JSON.parse(m[2]!) }; } catch {} } // catch-allow: non-JSON error body rethrows below
      throw e;
    }
  },
  setConfig: async (body: { mode?: DataMode; mode_chosen?: boolean;
                            data_path?: string | null; accept_risk?: boolean;
                            location?: StorageLocation; password?: string }): Promise<any> => {
    try { return await localCall("/config", undefined, body); }
    catch (e: any) {
      const m = /^(400|409) (.*)$/s.exec(messageOf(e, ""));
      if (m) { try { return { status: Number(m[1]), ...JSON.parse(m[2]!) }; } catch {} } // catch-allow: non-JSON error body rethrows below
      throw e;
    }
  },
  pushAll: (token: string) => localCall("/sync/push-all", undefined, { token }),
  pullAll: (token: string, owner: string) =>
    localCall("/sync/pull-all", undefined, { token, owner }),
  job: (id: string) => localCall(`/jobs/${id}`),
};

export async function chooseThisDevice(): Promise<boolean> {
  const r = await storage.setConfig({ mode: "local", mode_chosen: true }).catch(() => ({ status: 0 }));
  if (r?.status !== undefined) return false;
  dataMode.set("local");
  return true;
}

export async function restartSidecar(): Promise<boolean> {
  const invoke = await shellInvoke();
  if (!invoke) return false;
  await invoke("sidecar_restart");
  return waitForSidecar(120);
}

export function storeDownReason(e: unknown): string | null {
  const err = e as Partial<ApiError> | null | undefined;
  return err?.storeDown ? (err.reason || "") : null;
}

export const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));

export const docMidWrite = (d: { executed?: boolean; chunk_count?: number }): boolean =>
  d.executed === false && d.chunk_count !== undefined;

export function withoutClosedDocs(res: NavTreeRes, today = new Date().toISOString().slice(0, 10)): NavTreeRes {
  const open = (d: { valid_until?: string }) => !d.valid_until || d.valid_until > today;
  const domains = res.domains?.map(g => ({ ...g, docs: g.docs.filter(open) }));
  const unfiled = res.unfiled?.filter(open);
  const docs = (domains ?? []).reduce((n, g) => n + g.docs.length, 0) + (unfiled?.length ?? 0);
  return { ...res, domains, unfiled, ...(res.counts ? { counts: { ...res.counts, docs } } : {}) };
}

export type ImportApply = { mode?: ImportMode; replaceIds?: string[]; operationId?: string; itemKey?: string };
export type PreviewSource =
  | { pack: any } | { fragment: unknown }
  | { docs: Array<{ origin: string; title?: string; content_hash?: string }> };

async function importPackInChunks(pack: any, owner: string, scope?: Scope,
                                  onStep?: (p: PackProgress) => void,
                                  apply: ImportApply = {}): Promise<any> {
  const { chunks, tooBig } = chunkPack(pack);
  const zero = (): StageCounts => ({ nodes: 0, edges: 0, documents: 0 });
  const total = zero(), done = zero();
  for (const c of chunks) total[c.stage] += c.count;
  const out: any = {
    executed: true, too_big: tooBig, id_conflicts: [] as string[],
    merged: { nodes: { created: 0, matched: 0 }, edges: { created: 0 } },
    documents: { applied: 0, skipped: 0, total: total.documents },
    landed: emptyLanding(), receipted: apply.operationId !== undefined,
  };
  onStep?.({ total, done: { ...done } });
  let sent = 0;
  let receipts = apply.operationId !== undefined;
  for (const [i, c] of chunks.entries()) {
    const base: Record<string, unknown> = { pack: c.pack, owner };
    if (apply.mode) base.import_mode = apply.mode;
    if (apply.mode === "replace" && apply.replaceIds) base.replace_ids = apply.replaceIds;
    let r: any;
    try {
      const operationId = receipts
        ? await chunkOperationId(apply.operationId, `${apply.itemKey ?? "pack"}:${i}`) : undefined;
      r = await call("/ingest/pack", undefined,
                     operationId ? { ...base, operation_id: operationId } : base, scope);
      if (operationId && r?.executed === false && r.error === "receipt_atomicity_not_supported") {
        receipts = false;
        out.receipted = false;
        r = await call("/ingest/pack", undefined, base, scope);
      }
    } catch (e) {
      if (e && typeof e === "object") (e as any).sent = sent;
      throw e;
    }
    const n = r?.merged?.nodes || {};
    out.merged.nodes.created += n.created || 0;
    out.merged.nodes.matched += n.matched || 0;
    out.merged.edges.created += r?.merged?.edges?.created || 0;
    out.id_conflicts.push(...(r?.id_conflicts || []));
    out.documents.applied += r?.documents?.applied || 0;
    out.documents.skipped += r?.documents?.skipped || 0;
    if (r?.executed === false) return { ...out, executed: false, error: r.error, sent };
    addLanding(out.landed, r);
    sent++;
    done[c.stage] += c.count;
    onStep?.({ total, done: { ...done } });
  }
  return out;
}

async function importPreviewChunks(source: PreviewSource, owner: string, scope?: Scope,
                                   onStep?: (p: PackProgress) => void,
                                   cancelled?: () => boolean): Promise<ImportPreview> {
  const out = emptyPreview();
  const send = async (body: Record<string, unknown>) => {
    const r = await call("/import/preview", undefined, { ...body, owner }, scope);
    if (r?.executed === false || r?.error)
      throw new ApiError(String(r?.error || "preview failed"), { status: 200, code: String(r?.error || "") });
    addPreview(out, r);
  };
  if (!("pack" in source)) {
    await send(source);
    return out;
  }
  const { chunks, tooBig } = chunkPack(source.pack);
  out.tooBig = tooBig;
  const declared = packNodeIds(source.pack);
  const zero = (): StageCounts => ({ nodes: 0, edges: 0, documents: 0 });
  const total = zero(), done = zero();
  for (const c of chunks) total[c.stage] += c.count;
  onStep?.({ total, done: { ...done } });
  for (const c of chunks) {
    for (const part of splitForPreview(c))
      for (const body of previewRequests(part, declared)) {
        if (cancelled?.()) return out;
        await send(body);
      }
    done[c.stage] += c.count;
    onStep?.({ total, done: { ...done } });
  }
  return out;
}

export function viewScope() {
  const owner = cfg.owner, team = cfg.team;
  return { owner, team, key: JSON.stringify([owner, team, cfg.base, dataMode.get(),
    WEB, cfg.token, WEB ? csrfToken() : ""]) };
}

export async function viewAccess(scope: ReturnType<typeof viewScope>, signal?: AbortSignal) {
  const [me, changes] = await Promise.all([
    api.me({ cache: "no-store", signal }),
    localCall("/changes", { owner: scope.owner }, undefined, { team: scope.team || null }, signal),
  ]);
  if (!me.ok) { viewSessionCache.purge(); throw new Error("View access unavailable"); }
  const user = (await me.json()).user;
  const identity = typeof user?.email === "string" ? user.email : "";
  const marker = typeof changes?.marker === "string" ? changes.marker : "";
  if (!identity || !marker || scope.key !== viewScope().key || signal?.aborted) return null;
  return { session: JSON.stringify([scope.key, identity]), revision: marker };
}


async function previewDelete(path: string, body: Record<string, unknown>,
                             scope?: Scope): Promise<DeleteGuard> {
  const guard: DeleteGuard = { operation_id: crypto.randomUUID() };
  try {
    const p = await call(path, undefined, { ...body, dry_run: true }, scope);
    if (p?.executed && p.preview_complete && typeof p.preview_digest === "string")
      guard.preview_digest = p.preview_digest;
  } catch (e) { logError("api.preview-guard", e); }
  return guard;
}

async function applyDelete(path: string, body: Record<string, unknown>,
                           guard?: DeleteGuard, scope?: Scope): Promise<any> {
  const send = () => call(path, undefined, { ...body, ...(guard || {}) }, scope);
  try { return await send(); }
  catch (failure: any) {
    const status = Number(failure?.status) || 0;
    if (guard && (status === 0 || status === 502 || status === 504)
        && failure?.code !== "write_outcome_unknown") return send();
    throw failure;
  }
}

export function isWriteConflict(r: any): boolean {
  const code = r?.error ?? r?.code;
  return r?.status === "conflict" || r?.status === 409
    || code === "write_conflict" || code === "preview_conflict";
}

export const api = {
  me: (init: { cache?: RequestCache; signal?: AbortSignal } = {}): Promise<Response> =>
    webFetch("/api/me", init),
  communityDestinations: (signal?: AbortSignal): Promise<Response> =>
    webFetch("/api/community/agents/destinations", { cache: "no-store", signal }),
  roleRoster: async (owner: string) => {
    const scope = { team: cfg.team || null };
    const nodes = new Map<string, any>();
    const edges: GraphEdge[] = [];
    let offset = 0;
    for (;;) {
      const page = await call("/roles", { owner, roster: 1, limit: 100, offset }, undefined, scope);
      if (!page?.executed || !Array.isArray(page.roles) || !Array.isArray(page.relations))
        throw new Error(page?.error || "role roster unavailable");
      for (const r of page.roles) nodes.set(r.id, { ...r, label: r.title, kind: "concept" });
      for (const e of page.relations) edges.push({ ...e, source: e.from, target: e.to });
      if (page.next_offset == null) break;
      if (!Number.isInteger(page.next_offset) || page.next_offset <= offset)
        throw new Error("invalid role roster pagination");
      offset = page.next_offset;
    }
    return { nodes: [...nodes.values()], edges };
  },
  roleDetails: async (owner: string, roles: string[]): Promise<any[]> => {
    const scope = { team: cfg.team || null }, chunks: string[][] = [];
    for (let i = 0; i < roles.length; i += ROLE_BATCH) chunks.push(roles.slice(i, i + ROLE_BATCH));
    const pages = await Promise.all(chunks.map((ids) => call("/roles", { owner, roles: ids.join(","), detail: "procedures" }, undefined, scope)
      .then((page: any) => page?.executed && Array.isArray(page.reads) && page.reads.length === ids.length ? page.reads : ids.map(() => null), () => ids.map(() => null))));
    return pages.flat();
  },
  role: (owner: string, role: string, detail = false): Promise<any> =>
    call("/roles", { owner, role, ...(detail ? { detail: "procedures" } : {}) }, undefined, { team: cfg.team || null }),
  policies: async (owner: string): Promise<any> => {
    const scope = { team: cfg.team || null }, rows: any[] = [];
    let offset = 0;
    for (;;) {
      const page = await call("/policies", { owner, limit: 1000, offset }, undefined, scope);
      if (page?.executed === false || !Array.isArray(page?.policies)) return page;
      rows.push(...page.policies);
      if (page.next_offset == null) return { ...page, policies: rows, count: rows.length, next_offset: null };
      if (!Number.isInteger(page.next_offset) || page.next_offset <= offset)
        throw new Error("invalid policy pagination");
      offset = page.next_offset;
    }
  },
  roleHosts: (owner: string): Promise<any> =>
    call("/roles/hosts", { owner }, undefined, { team: cfg.team || null }),
  roleRules: (owner: string): Promise<any> =>
    call("/roles/rules", { owner }, undefined, { team: cfg.team || null }),
  roleRuleLines: (owner: string, role: string, host: string): Promise<any> =>
    call("/roles/rules", { owner, role, host }, undefined, { team: cfg.team || null }),
  roleCheck: (owner: string, role: string, output: string, host?: string): Promise<any> =>
    call("/roles/check", undefined, { owner, role, output, ...(host ? { host } : {}) }, { team: cfg.team || null }),
  roleExport: (owner: string, role: string, format: string): Promise<any> =>
    call("/roles/export", { owner, role, format }, undefined, { team: cfg.team || null }),
  evalCards: (owner: string, role: string, limit = 20) =>
    call("/eval-cards", { owner, role, limit }, undefined, { team: cfg.team || null }),
  health: () => call("/health"),
  changes: (owner: string): Promise<{ marker?: string }> => call("/changes", { owner }),
  viewL0: (owner: string) => call("/view", { owner }),
  graph: (owner: string, opts: { domain?: string; domains?: string[]; seed?: string;
                                 depth?: number; layout?: string;
                                 cone?: number } = {}) => {
    const { domains, ...rest } = opts;
    return call("/graph", { owner, ...rest,
                            ...(domains?.length ? { domains: domains.join(",") } : {}) });
  },
  graphRead: (owner: string, opts: { domains?: string[]; layout?: string; cone?: number },
      scope: Scope, signal: AbortSignal) => {
    const { domains, ...rest } = opts;
    const params = { owner, ...rest, marker: 1,
      ...(domains?.length ? { domains: domains.join(",") } : {}) };
    return accountMode() && !sidecarOnly("/graph")
      ? accountCall("/graph", params, undefined, scope, signal)
      : localCall("/graph", params, undefined, scope, signal);
  },
  recall: (owner: string, limit = 50) => call("/recall", { owner, limit, rank: "preference" }),
  search: (query: string, top_k = 20, options: SearchOptions = {}) => searchCall(query, top_k, options),
  brief: (query: string, max_excerpts = 3, options: { as_of?: string } = {}): Promise<any> =>
    call("/brief", { owner: cfg.owner, query, max_excerpts, ...options }, undefined, { team: cfg.team || null }),
  docTitleMatches: (title: string): Promise<{ docs?: { doc_id: string; title: string; temporal?: any }[] }> =>
    call("/docs", { owner: cfg.owner, title, detail: "summary", limit: 8 }),
  coupling: (owner: string, a: string, b: string) => call("/coupling", { owner, a, b }),
  domains: (owner: string, scope?: Scope) => call("/domains", { owner }, undefined, scope),
  conventions: (owner: string) => call("/conventions", { owner }),
  conventionsBuild: (owner: string, lang?: string) =>
    call("/conventions/build", undefined, { owner, lang }),
  types: (status?: string) => call("/types", { status }),
  typeRatify: (name: string, why: string) =>
    call("/types/ratify", undefined, { name, why, decided_by: "owner" }),
  typeReject: (name: string) =>
    call("/types/reject", undefined, { name }),
  typeRename: (from_name: string, to_name: string) =>
    call("/types/rename", undefined, { from_name, to_name }),
  typeReview: () => call("/types/review"),
  typeExport: (format: "json" | "owl" | "shacl" = "json", as_of?: string) =>
    call("/types/export", { format, as_of }),
  typeMerge: (from_name: string, into: string, why: string) =>
    call("/types/merge", undefined, { from_name, into, why, decided_by: "owner" }),
  typeUnmerge: (decision: string, why?: string) =>
    call("/types/unmerge", undefined, { decision, why, decided_by: "owner" }),
  activate: (owner: string, opts: Record<string, unknown> = {}) =>
    call("/activate", undefined, { owner, ...opts }),
  share: (owner: string, opts: { domain?: string; seed?: string; depth?: number; ids?: string } = {},
          scope?: Scope) =>
    call("/share", { owner, ...opts }, undefined, scope),
  promoteCandidates: (owner: string) => call("/promote-candidates", { owner }),
  suggestTies: (owner: string, node: string): Promise<SuggestTies> => call("/suggest-ties", { owner, node }),
  nodeContext: (owner: string, node: string, limit = 4, scope?: Scope,
                linksOffset = 0, evidence = false): Promise<NodeContext> =>
    call("/node-context", { owner, node, limit, links_offset: linksOffset,
      ...(evidence ? { evidence: 1 } : {}) }, undefined, scope),
  topicDescription: (owner: string, node: string, text: string, expected_content_hash: string,
                     scope?: Scope): Promise<TopicDescription> =>
    call("/topic-description", undefined, { owner, node, text, expected_content_hash }, scope),
  docGet: (owner: string, id: string, scope?: Scope): Promise<{
    executed: boolean; text?: string; title?: string; verified?: boolean;
    content_hash?: string; error?: string;
    chunk_count?: number;
    created_at?: string; content_time?: string;
  }> => call("/doc", { owner, id }, undefined, scope),
  docHighlights: (owner: string, doc_id: string, concept_id: string): Promise<{
    executed: boolean; ranges?: { char_start: number; char_end: number }[];
  }> => call("/doc/highlights", { owner, doc_id, concept_id }),
  docContext: (owner: string, doc_id: string): Promise<{
    executed: boolean;
    concepts?: { id: string; title: string; domain: string; count: number }[];
    sections?: { title: string; level: number; char_start: number }[];
    chunks?: { index: number; char_start: number }[];
  }> => call("/doc/context", { owner, doc_id }),
  docPut: (owner: string, text: string, id?: string, title?: string,
           contentTime?: string, origin?: string, topic?: string,
           expectedContentHash?: string, createOnly?: boolean): Promise<{
    executed: boolean; skipped?: boolean; doc_id?: string; content_hash?: string;
    chunks?: number; needs_embed?: boolean; content_time?: string; error?: string;
    created?: boolean; topic?: string; status?: string;
  }> => call("/doc/put", undefined, { owner, text, ...(id ? { id } : {}),
                                      ...(createOnly ? { create_only: true } : {}),
                                      ...(title === undefined ? {} : { title: title.trim() }),
                                      ...(contentTime === undefined ? {} : { content_time: contentTime }),
                                      ...(origin ? { origin } : {}),
                                      ...(topic ? { topic } : {}),
                                      ...(expectedContentHash ? { expected_content_hash: expectedContentHash } : {}) }),
  docPutFile: (owner: string, filename: string, data_b64: string,
               id?: string, title?: string, createOnly?: boolean): Promise<{
    executed: boolean; skipped?: boolean; doc_id?: string; source_format?: string;
    chunks?: number; needs_embed?: boolean; error?: string; note?: string;
    created?: boolean; status?: string;
  }> => call("/doc/put-file", undefined, { owner, filename, data_b64,
                                           ...(createOnly ? { create_only: true } : {}),
                                           ...(id ? { id } : {}),
                                           ...(title ? { title } : {}) }),
  docReembed: (owner: string, id: string): Promise<{ executed: boolean; queued?: number }> =>
    call("/doc/reembed", undefined, { owner, id }),
  evidenceBackfill: (owner: string, docId?: string): Promise<{
    executed: boolean; filled?: number; scanned?: number;
  }> => call("/evidence/backfill", undefined, { owner, ...(docId ? { doc_id: docId } : {}) }),
  docExtract: (owner: string, id: string, apply = false,
               candidates?: { title: string; one_liner?: string; source?: string;
                 candidate_id?: string; doc_id?: string; source_hash?: string;
                 spans?: { char_start: number; char_end: number; text: string }[];
                 extractor?: { name: string; version: string; runtime: string }; label?: string }[],
               approvedCandidateIds?: string[]): Promise<{
    executed: boolean; candidates?: { title: string; one_liner?: string; slug?: string;
      source?: string; candidate_id?: string; doc_id?: string; source_hash?: string;
      spans?: { char_start: number; char_end: number; text: string }[];
      extractor?: { name: string; version: string; runtime: string }; label?: string;
      evidence?: string; offset_unit?: string }[];
    applied?: { created: number; matched: number; created_ids?: string[] }; mentions?: number;
    domain?: string; error?: string;
  }> => call("/doc/extract", undefined, { owner, id, apply,
                                          ...(candidates ? { candidates } : {}),
                                          ...(approvedCandidateIds === undefined ? {} :
                                            { approved_candidate_ids: approvedCandidateIds }) }),
  docList: (owner: string): Promise<{
    executed: boolean; count?: number;
    docs?: { doc_id: string; title: string; origin: string; chunks: number;
             updated_at: string; topic?: string; topics?: string[];
             primary_concept_id?: string; primary_concept_title?: string; valid_until?: string }[];
  }> => bootRead(`docs|${owner}`, () => call("/docs", { owner })).then(res => {
    if (!isCommunitySpace(cfg.team) || !res.docs) return res;
    const today = new Date().toISOString().slice(0, 10);
    const docs = res.docs.filter((d: { valid_until?: string }) => !d.valid_until || d.valid_until > today);
    return { ...res, docs, count: docs.length };
  }),
  navTree: (owner: string, opts?: { nodes?: boolean; kind?: string; domain?: string;
                                     domains?: string[] },
           ): Promise<NavTreeRes> =>
    (opts ? (run: () => Promise<any>) => run() : (run: () => Promise<any>) => bootRead(`nav|${owner}`, run))(
    () => call("/nav-tree", { owner, ...(opts?.nodes ? { nodes: 1 } : {}),
                        ...(opts?.kind ? { kind: opts.kind } : {}),
                        ...(opts?.domain ? { domain: opts.domain } : {}),
                        ...(opts?.domains?.length ? { domains: opts.domains.join(",") } : {}) }))
      .then((res: NavTreeRes) => isCommunitySpace(cfg.team) ? withoutClosedDocs(res) : res),
  docsInRange: (owner: string, start: string, end: string, domain?: string,
                basis?: TimeBasis): Promise<{
    executed: boolean; total?: number; basis?: string;
    items?: { id: string; kind: string; title: string; ts: string; domain: string }[];
  }> => call("/docs-in-range", { owner, start, end, ...(domain ? { domain } : {}),
                                 ...(basis ? { basis } : {}) }),
  ledgerDrilldown: (owner: string, domain: string, mark: string, seed?: string, subtree?: boolean): Promise<{
    executed: boolean; total?: number;
    items?: { concept_id: string; title: string; one_liner: string; domain?: string }[];
  }> => call("/ledger-drilldown", { owner, domain, mark, ...(seed ? { seed } : {}), ...(subtree ? { subtree: "1" } : {}) }),
  agentWrites: (owner: string, days = 14): Promise<import("./agent-writes").AgentWrites> =>
    call("/agent-writes", { owner, days }),
  edgeContext: (owner: string, src: string, dst: string, type: string): Promise<{
    executed: boolean; evidence?: string; confidence?: number;
    src?: { id: string; title?: string; one_liner?: string;
            excerpt?: { doc_id: string; excerpt: string } | null };
    dst?: { id: string; title?: string; one_liner?: string;
            excerpt?: { doc_id: string; excerpt: string } | null };
  }> => call("/edge-context", { owner, src, dst, type }),
  docListPage: (owner: string, opts?: { cursor?: string; limit?: number; detail?: "full" | "summary" }): Promise<{
    executed?: boolean; has_more?: boolean; next_cursor?: string;
    docs?: { doc_id: string; title: string; origin?: string; content_hash?: string }[];
  }> => call("/docs", {
    owner,
    ...(opts?.detail ? { detail: opts.detail } : {}),
    ...(opts?.limit ? { limit: opts.limit } : {}),
    ...(opts?.cursor ? { cursor: opts.cursor } : {}),
  }),
  ingestFragment: (fragment: unknown) => call("/ingest/fragment", undefined, fragment),
  importPack: importPackInChunks,
  importPreview: importPreviewChunks,
  importFolderPreview: (body: { path: string; mode?: "auto" | "graph" | "markdown";
                                mapping?: unknown; namespace?: string; owner?: string }): Promise<any> =>
    localCall("/import/folder/preview", undefined, body),
  importFolderApply: (body: { path: string; mode?: "auto" | "graph" | "markdown";
                              mapping?: unknown; namespace?: string; owner?: string }): Promise<any> =>
    localCall("/import/folder/apply", undefined, body),
  importGraph: (body: { action: "plan" | "apply"; source: unknown; mapping?: unknown;
                        namespace?: string; owner?: string;
                        id_map?: Record<string, string>; kind_map?: Record<string, string>;
                        title_map?: Record<string, string> }, scope?: Scope): Promise<any> =>
    call("/import/graph", undefined, body, scope),
  backup: (out: string) => call("/backup", undefined, { out }),
  pin: (episode: string) => call("/pin", undefined, { episode }),

  domainRename: (owner: string, old: string, next: string): Promise<{
    executed: boolean; moved?: number; error?: string;
  }> => call("/domain/rename", undefined, { owner, old, new: next }),

  previewDeleteNode: (owner: string, node: string): Promise<DeleteGuard> =>
    previewDelete("/delete", { owner, node }),
  deleteNode: (owner: string, node: string, guard?: DeleteGuard): Promise<{
    executed: boolean; found?: boolean;
    deleted?: { node: number; edges: number }; note?: string; error?: string; status?: string;
  }> => applyDelete("/delete", { owner, node }, guard),
  previewDeleteEdge: (owner: string, from: string, to: string, type: string): Promise<DeleteGuard> =>
    previewDelete("/delete-edge", { owner, from, to, type }),
  deleteEdge: (owner: string, from: string, to: string, type: string, guard?: DeleteGuard): Promise<{
    executed: boolean; found?: boolean; deleted?: { edges: number }; note?: string; error?: string;
    status?: string;
  }> => applyDelete("/delete-edge", { owner, from, to, type }, guard),
  previewDocDelete: (owner: string, id: string, scope?: Scope): Promise<DeleteGuard> =>
    previewDelete("/doc/delete", { owner, id }, scope),
  docDelete: (owner: string, id: string, scope?: Scope, guard?: DeleteGuard): Promise<{
    executed: boolean; deleted_meta?: number; deleted_chunks?: number; error?: string; status?: string;
  }> => applyDelete("/doc/delete", { owner, id }, guard, scope),

  editNode: (node: { id: string; type: string } & Record<string, unknown>, rev: number) =>
    call("/ingest/fragment", undefined, { owner: cfg.owner, nodes: [{ ...node, expected_rev: rev }] }),

  connectStart: () => call("/connect/start", undefined, {}),
  connectStatus: (state: string) => call("/connect/status", { state }),
  jobStatus: (jobId: string) => call(`/jobs/${jobId}`),
};

export const conversionApi = {
  capabilities: (): Promise<{ enabled: boolean; subject: string; pending?: { id: string; name: string; topic: string; fingerprint: string; conventionsPolicy?: ConventionsPolicy } | null }> =>
    call("/conversion/capabilities", undefined, undefined, { team: null }),
  preflight: async (topic: string, conventions_policy: ConventionsPolicy = "retain"): Promise<ConversionCheck> => {
    const { waitForInventory } = await import("./conversion-inventory");
    return waitForInventory(topic,
      () => call("/conversion/preflight", undefined, { topic, conventions_policy }, { team: null }),
      ticket => call(`/conversion/inventory/${encodeURIComponent(ticket)}`, undefined, undefined, { team: null }));
  },
  reserve: (body: { id: string; name: string; topic: string; fingerprint: string; conventions_policy?: ConventionsPolicy }): Promise<ConversionRun> =>
    call("/conversion/runs", undefined, body, { team: null }),
  status: (id: string): Promise<ConversionRun> => call(`/conversion/runs/${encodeURIComponent(id)}`, undefined, undefined, { team: null }),
  resume: (id: string): Promise<ConversionRun> => call(`/conversion/runs/${encodeURIComponent(id)}/resume`, undefined, {}, { team: null }),
  cancel: (id: string): Promise<ConversionRun> => call(`/conversion/runs/${encodeURIComponent(id)}/cancel`, undefined, {}, { team: null }),
};

const BOOT_READ_MS = 10_000;
const bootReads = new Map<string, { at: number; p: Promise<any> }>();
function bootRead<T>(key: string, run: () => Promise<T>): Promise<T> {
  const k = `${key}|${cfg.team}`;
  const hit = bootReads.get(k);
  if (!hit) return run();
  bootReads.delete(k);
  if (Date.now() - hit.at > BOOT_READ_MS) return run();
  return hit.p.catch(() => run());
}
function primeBootReads(): void {
  if (new URLSearchParams(location.search).get("space")) return;
  const owner = cfg.owner;
  const at = Date.now();
  const docs = api.docList(owner);
  const nav = api.navTree(owner);
  docs.catch(() => {}); nav.catch(() => {}); // catch-allow: suppress unhandled rejection on prefetched promises consumed later
  bootReads.set(`docs|${owner}|${cfg.team}`, { at, p: docs });
  bootReads.set(`nav|${owner}|${cfg.team}`, { at, p: nav });
}

export async function ensureWebAuth(): Promise<boolean> {
  if (!CSRF_COOKIE.test(document.cookie)) {
    viewSessionCache.purge();
    location.assign("/login");
    return false;
  }
  primeBootReads();
  try {
    const res = await api.me();
    if (res.ok) {
      const me = await res.clone().json().catch(() => null);
      noteMe(me);
      bindSpaceToAccount(await accountTag(me));
      return true;
    }
  } catch (e) { logError("api.session-check", e); }
  viewSessionCache.purge();
  location.assign("/login");
  return false;
}

export async function selfHostedSignOut(): Promise<void> {
  try {
    await webFetch("/logout", { method: "POST" });
  } catch (e) { logError("api.logout", e); }
  viewSessionCache.purge();
  location.assign("/login");
}

export async function selfHostedSeats(): Promise<any | null> {
  try {
    const r = await webFetch("/api/selfhost/seats");
    return r.ok ? await r.json() : null;
  } catch { return null; }
}

export async function pollJob(jobId: string, onTick?: (s: any) => void,
                             { intervalMs = 900, timeoutMs = 300000,
                               status = api.jobStatus } = {}): Promise<any> {
  const t0 = Date.now();
  for (;;) {
    const s = await status(jobId);
    onTick?.(s);
    if (s.status === "done") return s;
    if (s.status === "error") throw new Error(s.error || "sync job failed");
    if (Date.now() - t0 > timeoutMs) throw new Error("sync timed out");
    await sleep(intervalMs);
  }
}
