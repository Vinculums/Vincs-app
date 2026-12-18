import { viewSessionCache } from "./view-session-cache";
import { SELF_HOSTED_BUILD } from "./self-hosted";
import type { DataMode } from "./api-types";

const BASE_KEY = "vinc.sidecar.base";
const TOKEN_KEY = "vinc.sidecar.token";
const OWNER_KEY = "vinc.owner";
const LANG_KEY = "vinc.lang";
const TEAM_KEY = "vinc.team";
const TEAM_NAME_KEY = "vinc.team.name";
const TEAM_ACCOUNT_KEY = "vinc.team.account";

export const IN_SHELL =
  location.protocol === "tauri:" || location.hostname === "tauri.localhost";
const DEFAULT_BASE = IN_SHELL ? "http://127.0.0.1:8787" : location.origin;

export const WEB = !IN_SHELL && (SELF_HOSTED_BUILD
  || (location.hostname !== "localhost" && location.hostname !== "127.0.0.1"));

const MODE_KEY = "vinc.mode";

export const dataMode = {
  get(): DataMode | null {
    const v = localStorage.getItem(MODE_KEY);
    return v === "account" || v === "local" ? v : null;
  },
  set(v: DataMode) { viewSessionCache.clear(); localStorage.setItem(MODE_KEY, v); },
};

export function accountMode(): boolean {
  return IN_SHELL && dataMode.get() === "account";
}

export function remote(): boolean {
  return WEB || accountMode();
}

function savedName(team: string): string {
  if (!team) return "";
  try {
    const saved = JSON.parse(localStorage.getItem(TEAM_NAME_KEY) || "null") as { id?: unknown; name?: unknown } | null;
    return saved && saved.id === team && typeof saved.name === "string" ? saved.name : "";
  } catch { return ""; }
}

function savedSpace(): { team: string; name: string } {
  const team = localStorage.getItem(TEAM_KEY) || "";
  return { team, name: savedName(team) };
}

let tab = savedSpace();
let account = "";
let sidecarToken = !IN_SHELL && !WEB && typeof (globalThis as { __VINC_SIDECAR_TOKEN__?: unknown }).__VINC_SIDECAR_TOKEN__ === "string"
  ? String((globalThis as { __VINC_SIDECAR_TOKEN__?: unknown }).__VINC_SIDECAR_TOKEN__)
  : "";
if (typeof localStorage !== "undefined") localStorage.removeItem(TOKEN_KEY);

export interface AccountTag { tag: string; earlier: string }

async function digestTag(who: string): Promise<string> {
  if (!who) return "";
  try {
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`vinc.space|${who}`));
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
  } catch { return who; }
}

export async function accountTag(me: unknown): Promise<AccountTag> {
  const user = (me as { user?: { public_id?: unknown; email?: unknown; username?: unknown } | null } | null)?.user;
  const id = typeof user?.public_id === "string" ? user.public_id.trim() : "";
  const email = typeof user?.email === "string" ? user.email.trim().toLowerCase() : "";
  const name = typeof user?.username === "string" ? user.username.trim() : "";
  const contact = await digestTag(email ? `email:${email}` : name ? `user:${name}` : "");
  if (!id) return { tag: contact, earlier: "" };
  return { tag: await digestTag(`id:${id}`), earlier: contact };
}

export function bindSpaceToAccount({ tag, earlier }: AccountTag): boolean {
  account = tag;
  if (!tag) return false;
  const team = localStorage.getItem(TEAM_KEY) || "";
  const owner = localStorage.getItem(TEAM_ACCOUNT_KEY) || "";
  if (!team || !owner || (earlier && owner === earlier)) {
    if (team) localStorage.setItem(TEAM_ACCOUNT_KEY, tag);
    else localStorage.removeItem(TEAM_ACCOUNT_KEY);
    return false;
  }
  if (owner === tag) return false;
  for (const key of [TEAM_KEY, TEAM_NAME_KEY, TEAM_ACCOUNT_KEY]) localStorage.removeItem(key);
  tab = { team: "", name: "" };
  viewSessionCache.clear();
  return true;
}

export function onSpaceChangedElsewhere(fn: () => void): void {
  addEventListener("storage", (event) => {
    if (event.key === TEAM_KEY && remote() && (event.newValue || "") !== tab.team) fn();
  });
}

export const cfg = {
  get base(): string { return localStorage.getItem(BASE_KEY) || DEFAULT_BASE; },
  set base(v: string) { viewSessionCache.clear(); localStorage.setItem(BASE_KEY, v); },
  get token(): string { return sidecarToken; },
  set token(v: string) {
    viewSessionCache.clear();
    sidecarToken = v || "";
    if (typeof localStorage !== "undefined") localStorage.removeItem(TOKEN_KEY);
  },
  get owner(): string { return localStorage.getItem(OWNER_KEY) || "tenant:local"; },
  set owner(v: string) { viewSessionCache.clear(); localStorage.setItem(OWNER_KEY, v); },
  get lang(): "en" | "ko" {
    const v = localStorage.getItem(LANG_KEY);
    if (v === "ko" || v === "en") return v;
    return "en";
  },
  set lang(v: "en" | "ko") { localStorage.setItem(LANG_KEY, v); },
  get team(): string { return remote() ? tab.team : ""; },
  set team(v: string) {
    viewSessionCache.clear();
    if (tab.team !== v) tab.name = "";
    tab.team = v;
    if ((localStorage.getItem(TEAM_KEY) || "") !== v) localStorage.removeItem(TEAM_NAME_KEY);
    if (v) {
      localStorage.setItem(TEAM_KEY, v);
      if (account) localStorage.setItem(TEAM_ACCOUNT_KEY, account);
      else localStorage.removeItem(TEAM_ACCOUNT_KEY);
    } else {
      localStorage.removeItem(TEAM_KEY);
      localStorage.removeItem(TEAM_ACCOUNT_KEY);
    }
  },
  get teamName(): string { return this.team ? tab.name : ""; },
  set teamName(v: string) {
    const team = this.team;
    tab.name = team ? v : "";
    if ((localStorage.getItem(TEAM_KEY) || "") !== tab.team) return;
    if (team && v) localStorage.setItem(TEAM_NAME_KEY, JSON.stringify({ id: team, name: v }));
    else localStorage.removeItem(TEAM_NAME_KEY);
  },
};

export async function shellInvoke():
    Promise<(<T = unknown>(cmd: string, args?: any) => Promise<T>) | null> {
  if (!IN_SHELL) return null;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke as any;
  } catch {
    return null;
  }
}

export function messageOf(e: unknown, fallback?: string): string {
  const m = (e as { message?: unknown } | null | undefined)?.message;
  if (m) return String(m);
  return fallback ?? String(e);
}

export function logError(location: string, error: unknown): void {
  const message = messageOf(error, "unknown error");
  console.warn(`[${location}] ${message}`);
  void shellInvoke().then((invoke) => {
    if (invoke) return invoke("plugin:log|log", { level: 4, message, location });
  }).catch(() => undefined);
}
