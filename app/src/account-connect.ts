import { cfg, forgetMemberKey, logError, shellInvoke, sleep } from "./api";

const K_KEY = "vinc.sync.key";
const K_MCP = "vinc.mcp.key";
const K_MAIL = "vinc.sync.email";
const K_USER = "vinc.sync.username";
const K_LINKED = "vinc.sync.linked";

let connectGeneration = 0;

let secretOk: boolean | null = null;

async function secretStore(): Promise<((c: string, a?: any) => Promise<any>) | null> {
  const invoke = await shellInvoke();
  if (!invoke) return null;
  if (secretOk === null) {
    secretOk = await invoke("secret_available").then(Boolean).catch(() => false);
  }
  return secretOk ? invoke : null;
}

function teamKeyName(subject: string, team: string): string {
  if (!/^user:[0-9a-f-]{36}$/i.test(subject)
      || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(team))
    throw new Error("key_graph_scope_mismatch");
  return `vinc.team.key.${subject}.${team}`;
}
export async function teamAccountKey(subject: string, team: string): Promise<string> {
  const name = teamKeyName(subject, team);
  const store = await secretStore();
  if (!store) return "";
  const held = await store("secret_get", { name });
  return typeof held === "string" ? held.trim() : "";
}
export async function setTeamAccountKey(subject: string, team: string, key: string): Promise<void> {
  const name = teamKeyName(subject, team);
  const store = await secretStore();
  if (!store) throw new Error("team_key_vault_unavailable");
  await store("secret_set", { name, value: key });
}

export async function setDeviceSecret(name: string, value: string): Promise<boolean> {
  const store = await secretStore();
  if (!store) return false;
  await store("secret_set", { name, value });
  return true;
}

export function keyIsOnDisk(): boolean {
  return secretOk === false && !!(localStorage.getItem(K_KEY) || "").trim();
}

export async function accountKey(): Promise<string> {
  const store = await secretStore();
  const legacy = (localStorage.getItem(K_KEY) || "").trim();
  if (!store) return legacy;
  const held = await store("secret_get", { name: K_KEY }).catch(() => null);
  if (typeof held === "string" && held.trim()) {
    if (legacy) localStorage.removeItem(K_KEY);
    return held.trim();
  }
  if (legacy) {
    await store("secret_set", { name: K_KEY, value: legacy });
    localStorage.removeItem(K_KEY);
    return legacy;
  }
  return "";
}

export async function setAccountKey(value: string): Promise<void> {
  return storeKey(value);
}

async function storeKey(value: string): Promise<void> {
  const store = await secretStore();
  if (store) {
    await store("secret_set", { name: K_KEY, value });
    localStorage.removeItem(K_KEY);
  } else {
    localStorage.setItem(K_KEY, value);
  }
  localStorage.setItem(K_LINKED, "1");
  forgetMemberKey();
  dispatchEvent(new CustomEvent("vinc:linked"));
}

export function hasAccount(): boolean {
  return !!(localStorage.getItem(K_LINKED) || localStorage.getItem(K_KEY)
            || localStorage.getItem(K_USER) || localStorage.getItem(K_MAIL) || "");
}

export function accountWho(): string | null {
  const username = localStorage.getItem(K_USER) || "";
  const email = localStorage.getItem(K_MAIL) || "";
  const key = (localStorage.getItem(K_KEY) || "").trim();
  if (!username && !email && !key) return null;
  return username ? `@${username}` : (email || key.slice(0, 12) + "…");
}

export function accountMe(): { user: { email: string; username: string } } {
  return { user: { email: localStorage.getItem(K_MAIL) || "", username: localStorage.getItem(K_USER) || "" } };
}

export function forgetAccount(): void {
  abortConnect();
  forgetMemberKey();
  localStorage.removeItem(K_LINKED);
  localStorage.removeItem(K_KEY);
  localStorage.removeItem(K_MAIL);
  localStorage.removeItem(K_USER);
  void secretStore().then((s) => s && s("secret_delete", { name: K_KEY })).catch((e) => logError("account-connect.secret-delete", e));
  void secretStore().then((s) => s && s("secret_delete", { name: K_MCP })).catch((e) => logError("account-connect.secret-delete", e));
  dispatchEvent(new CustomEvent("vinc:unlinked"));
}

export async function mcpKeyPresent(): Promise<boolean> {
  const store = await secretStore();
  if (!store) return false;
  const held = await store("secret_get", { name: K_MCP }).catch(() => null);
  return typeof held === "string" && !!held.trim();
}

async function storeMcpKey(value: string): Promise<void> {
  const store = await secretStore();
  if (!store) return;
  if (value) await store("secret_set", { name: K_MCP, value }).catch(() => null);
  else await store("secret_delete", { name: K_MCP }).catch(() => null);
}

function abortConnect(): void { connectGeneration++; }

export async function openBrowser(url: string): Promise<void> {
  const invoke = await shellInvoke();
  if (invoke) await invoke("plugin:shell|open", { path: url });
  else window.open(url, "_blank", "noopener,noreferrer");
}

type ConnectResult = "connected" | "expired" | "aborted" | "failed";

export async function connectAccount(onState?: (s: "opening" | "waiting") => void,
                                     opts: { via?: "google"; signal?: AbortSignal;
                                             onLink?: (url: string) => void } = {}): Promise<ConnectResult> {
  const generation = ++connectGeneration;
  const canceled = () => generation !== connectGeneration || !!opts.signal?.aborted;
  const { api } = await import("./api");
  try {
    if (canceled()) return "aborted";
    const { state } = await api.connectStart();
    if (canceled()) return "aborted";
    const port = new URL(cfg.base).port || "8787";
    const via = opts.via ? `&via=${opts.via}` : "";
    const url = `https://vincs.io/connect-app/#port=${port}&state=${encodeURIComponent(state)}&mcp=1${via}`;
    opts.onLink?.(url);
    onState?.("opening");
    await openBrowser(url).catch((e) => logError("account-connect.open-browser", e));
    if (canceled()) return "aborted";
    onState?.("waiting");
    for (let i = 0; i < 300 && !canceled(); i++) {
      await sleep(2000);
      if (canceled()) return "aborted";
      const st = await api.connectStatus(state).catch(() => null);
      if (canceled()) return "aborted";
      if (!st) continue;
      if (st.status === "delivered") {
        await storeKey(st.key);
        await storeMcpKey(st.mcp_key || "");
        if (st.email) localStorage.setItem(K_MAIL, st.email);
        if (st.username) localStorage.setItem(K_USER, st.username);
        else localStorage.removeItem(K_USER);
        return "connected";
      }
      if (st.status === "expired") return "expired";
    }
    return canceled() ? "aborted" : "failed";
  } catch {
    return canceled() ? "aborted" : "failed";
  }
}
