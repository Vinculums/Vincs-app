import { viewSessionCache } from "./view-session-cache";
import { ApiError, parseEnvelope, localFailure, type AccountFailureKind } from "./api-error";
import type { Scope, SearchOptions } from "./api-types";
import { cfg, WEB, dataMode, accountMode, shellInvoke, messageOf } from "./api-config";
import { receiptId, settleReceipted, WRITE_MAY_HAVE_SAVED } from "./write-receipt";

const CSRF_COOKIE = /(?:^|;\s*)(?:__Host-csrf|vinc-csrf)=([^;]+)/;
function csrfToken(): string {
  const m = document.cookie.match(CSRF_COOKIE);
  return m ? decodeURIComponent(m[1]!) : "";
}

function webFetch(path: string, init: { method?: "GET" | "POST"; cache?: RequestCache; signal?: AbortSignal;
                                        json?: unknown } = {}): Promise<Response> {
  const post = init.method === "POST";
  const json = "json" in init;
  return fetch(new URL(path, location.origin), {
    ...(post ? { method: "POST" } : {}),
    credentials: "include",
    ...("cache" in init ? { cache: init.cache } : {}),
    ...("signal" in init ? { signal: init.signal } : {}),
    ...(post ? { headers: { ...(json ? { "Content-Type": "application/json" } : {}), "X-CSRF-Token": csrfToken() } } : {}),
    ...(json ? { body: JSON.stringify(init.json) } : {}),
  });
}

const SIDECAR_ONLY = ["/health", "/connect/", "/sync", "/backup", "/space/", "/config",
                      "/shutdown", "/import/folder/"];
const sidecarOnly = (path: string): boolean =>
  SIDECAR_ONLY.some((p) => path === p || path.startsWith(p));

import { ScopedCredentials, type CredentialIdentity } from "./credential-scope";
const credentials = new ScopedCredentials({
  personal: async () => (await import("./account-connect")).accountKey(),
  team: async (subject, team) => (await import("./account-connect")).teamAccountKey(subject, team),
  save: async (subject, team, key) => (await import("./account-connect")).setTeamAccountKey(subject, team, key),
  inspect: async key => {
    const response = await viaProxy(key, "GET", "/spaces", { identity: "1" }, undefined, "");
    if (!response.ok) throw new Error(response.status === 401 ? "invalid_key" : "credential_identity_unavailable");
    return response.json() as Promise<CredentialIdentity>;
  },
});
async function memberKey(team = ""): Promise<string> {
  return team ? credentials.forTeam(team) : credentials.personal();
}
export async function hasTeamCredential(team: string): Promise<boolean> {
  return !!await memberKey(team);
}
export async function bindTeamCredential(team: string, key: string): Promise<void> {
  await credentials.bind(team, key);
  viewSessionCache.purge();
}
export function forgetMemberKey(): void { viewSessionCache.purge(); credentials.forget(); }

function accountFailure(message: string, kind: AccountFailureKind,
                        status = 0, code = "unknown", body?: unknown, reason?: string): ApiError {
  const err = new ApiError(message, { status, code, account: kind, body, ...(reason ? { reason } : {}) });
  if (kind === "signIn") dispatchEvent(new CustomEvent("vinc:signin-required"));
  if (kind === "teamKey") dispatchEvent(new CustomEvent("vinc:team-key-required"));
  return err;
}

let accountSuccess = 0;
let accountProbe: { key: string; team: string; promise: Promise<void> } | null = null;

async function confirmAccountConnectivity(key: string, team: string): Promise<void> {
  if (accountProbe?.key === key && accountProbe.team === team) return accountProbe.promise;
  const before = accountSuccess;
  const promise = (async () => {
    const probe = await viaProxy(key, "GET", "/changes", {}, undefined, team).catch(() => null);
    if (!accountMode() || cfg.team !== team || await memberKey(team).catch(() => "") !== key) return;
    if (probe && probe.status < 500) {
      dispatchEvent(new CustomEvent("vinc:account-reachable"));
    } else if (accountSuccess === before) {
      dispatchEvent(new CustomEvent("vinc:account-unreachable"));
    }
  })();
  accountProbe = { key, team, promise };
  try { await promise; }
  finally { if (accountProbe?.promise === promise) accountProbe = null; }
}

async function logSearchFailure(status: number, duration: number): Promise<void> {
  const message = `GET /api/graph/search failed status=${status} duration_ms=${Math.round(duration)}`;
  console.warn(`[search] ${message}`);
  const invoke = await shellInvoke();
  if (invoke) await invoke("plugin:log|log", { level: 4, message, location: "search" })
    .catch(() => undefined);
}

async function viaProxy(key: string, method: "GET" | "POST", path: string,
                        params: Record<string, string>, body: unknown,
                        team: string, signal?: AbortSignal): Promise<Response> {
  const started = performance.now();
  let response: Response;
  try {
    response = await fetch(new URL("/space/proxy", cfg.base), {
      method: "POST", signal,
      headers: {
        ...(cfg.token ? { Authorization: `Bearer ${cfg.token}` } : {}),
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        method, path, params, token: key,
        ...(method === "POST" ? { body } : {}),
        ...(team ? { team } : {}),
      }),
    });
  } catch (failure) {
    if (path === "/search") await logSearchFailure(0, performance.now() - started);
    throw failure;
  }
  if (path === "/search" && !response.ok)
    await logSearchFailure(response.status, performance.now() - started);
  return response;
}

async function accountCall(path: string, params: Record<string, string | number | undefined> | undefined,
                           body: unknown, scope?: Scope, signal?: AbortSignal): Promise<any> {
  const team = scope ? scope.team || "" : cfg.team;
  const key = await memberKey(team).catch(error => {
    if (error?.message === "personal_key_required") throw accountFailure("sign in required", "signIn", 401);
    if (team) throw accountFailure(String(error?.message || "team key required"), "teamKey", 401);
    throw error;
  });
  if (!key) throw accountFailure(team ? "team key required" : "sign in required", team ? "teamKey" : "signIn", 401);
  const bound = !!team && key !== await credentials.personal().catch(() => "");
  const q: Record<string, string> = {};
  for (const [k, v] of Object.entries(params || {}))
    if (v !== undefined && v !== "") q[k] = String(v);
  const method = body !== undefined ? "POST" : "GET";
  let res: Response;
  try {
    res = await viaProxy(key, method, path, q, body, team, signal);
  } catch (e: any) {
    if (signal?.aborted) throw e;
    throw new Error(`engine unreachable: ${messageOf(e)}`);
  }
  if (res.ok) {
    accountSuccess++;
    if (method === "POST") announceWrite(path, body);
    return res.json();
  }
  const b: any = await res.json().catch(() => ({}));
  const { code, detail, reason } = parseEnvelope(b);
  if (res.status === 401 && code === "unauthorized") {
    throw accountFailure("engine session rejected", "other", res.status, code);
  }
  if (res.status === 504 && (code === "graph_write_pending" || code === "write_outcome_unknown")) {
    const message = method === "POST" && !receiptId(body) ? WRITE_MAY_HAVE_SAVED : detail || "graph write pending";
    throw accountFailure(message, "other", res.status, code, b);
  }
  if (res.status === 502 || res.status === 503 || res.status === 504) {
    if (path !== "/search") await confirmAccountConnectivity(key, team);
    throw accountFailure(detail || "account unreachable", "unreachable", res.status, code,
                         res.status === 504 ? b : undefined);
  }
  if (res.status === 401 && code === "not_authenticated") {
    if (team && (reason === "key_graph_scope_mismatch" || (bound && reason === "invalid_key"))) {
      forgetMemberKey();
      throw accountFailure(detail, "teamKey", 401, code);
    }
    const probe = await viaProxy(key, "GET", "/spaces", {}, undefined, "").catch(() => null);
    if (probe && probe.status === 401) {
      forgetMemberKey();
      throw accountFailure(detail, bound ? "teamKey" : "signIn", 401, code);
    }
    throw accountFailure(detail, "other", 401, code, undefined, reason);
  }
  throw accountFailure(`${res.status} ${detail || JSON.stringify(b)}`, "other", res.status, code,
                       detail && res.status !== 429 ? undefined : b, reason);
}

async function call(path: string, params?: Record<string, string | number | undefined>,
                    body?: unknown, scope?: Scope): Promise<any> {
  const send = (at?: Scope): Promise<any> => accountMode() && !sidecarOnly(path)
    ? accountCall(path, params, body, at) : localCall(path, params, body, at);
  const id = receiptId(body);
  if (!id) return send(scope);
  const pinned: Scope = { team: (scope ? scope.team || "" : cfg.team) || null };
  const result = await settleReceipted(id, () => send(pinned),
    operationId => call("/operation-status", { operation_id: operationId }, undefined, pinned));
  if (result?.recovered === true && result.executed !== false) announceWrite(path, body);
  return result;
}


async function searchCall(query: string, top_k: number, options: SearchOptions = {}): Promise<any> {
  const scope = { team: cfg.team || null };
  const mode = dataMode.get();
  for (let attempt = 0; ; attempt++) {
    const started = performance.now();
    try {
      const result = await call("/search", { query, top_k, ...options,
        historical: options.historical === undefined ? undefined : String(options.historical) }, undefined, scope);
      if (result?.error || result?.executed === false) {
        if (accountMode()) await logSearchFailure(200, performance.now() - started);
        throw accountFailure("search response rejected", "other", 200, "search_rejected");
      }
      return result;
    }
    catch (failure: any) {
      const status = Number(failure?.status) || 0;
      if (attempt === 0 && status >= 500 && status < 600 && dataMode.get() === mode
          && cfg.team === (scope.team || "")) continue;
      if (failure?.account === "unreachable" && accountMode()) {
        const key = await memberKey(scope.team || "").catch(() => "");
        if (key && dataMode.get() === mode && cfg.team === (scope.team || ""))
          await confirmAccountConnectivity(key, scope.team || "");
      }
      throw failure;
    }
  }
}

async function localCall(path: string, params?: Record<string, string | number | undefined>,
                         body?: unknown, scope?: Scope, signal?: AbortSignal): Promise<any> {
  const url = new URL(WEB ? "/api/graph" + path : path, cfg.base);
  for (const [k, v] of Object.entries(params || {}))
    if (v !== undefined && v !== "") url.searchParams.set(k, String(v));
  const team = scope ? scope.team || "" : cfg.team;
  if (WEB && team) url.searchParams.set("team", team);
  const isWrite = body !== undefined;
  const res = await fetch(url, {
    signal,
    method: isWrite ? "POST" : "GET",
    ...(WEB ? { credentials: "include" as const } : {}),
    ...(WEB && path === "/changes" ? { cache: "no-store" as const } : {}),
    headers: {
      ...(!WEB && cfg.token ? { Authorization: `Bearer ${cfg.token}` } : {}),
      ...(isWrite ? { "Content-Type": "application/json" } : {}),
      ...(WEB && isWrite ? { "X-CSRF-Token": csrfToken() } : {}),
    },
    body: isWrite ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    if (res.status === 401 || res.status === 403) viewSessionCache.purge();
    if (WEB && res.status === 401) {
      location.assign("/login");
      throw new Error("session expired");
    }
    throw localFailure(res.status, await res.text());
  }
  if (isWrite) announceWrite(path, body);
  return res.json();
}

function announceWrite(path: string, body: unknown): void {
  if ((body as { dry_run?: unknown } | null)?.dry_run === true) return;
  if (path === "/import/folder/preview" || path === "/import/preview") return;
  if (path === "/import/graph" && (body as { action?: unknown } | null)?.action === "plan") return;
  if (path.startsWith("/sync") || path.startsWith("/connect/")) return;
  dispatchEvent(new CustomEvent("vinc:write"));
}

export { CSRF_COOKIE, csrfToken, webFetch, sidecarOnly, accountCall, call, searchCall, localCall };
