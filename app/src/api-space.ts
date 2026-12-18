import { cfg, WEB, accountMode, remote } from "./api-config";
import { call, webFetch } from "./api-transport";
import { communityFromAddress } from "./space-picker";
import { selfHosted } from "./self-hosted";

const writableCache = new Map<string, Promise<boolean>>();
export function canWriteHere(team: string = cfg.team): Promise<boolean> {
  if (!team) return Promise.resolve(true);
  if (isCommunitySpace(team)) return Promise.resolve(false);
  let p = writableCache.get(team);
  if (!p) {
    p = teamsApi.list({ throwOnError: true })
      .then((rows) => rows.some((t) => t.id === team && ["editor", "admin"].includes(t.role)))
      .catch(() => { writableCache.delete(team); return true; });
    writableCache.set(team, p);
  }
  return p;
}

const adminCache = new Map<string, Promise<boolean>>();
export function canAdminHere(team: string = cfg.team): Promise<boolean> {
  if (!team) return Promise.resolve(true);
  if (isCommunitySpace(team)) return Promise.resolve(false);
  let p = adminCache.get(team);
  if (!p) {
    p = teamsApi.list({ throwOnError: true })
      .then((rows) => rows.some((t) => t.id === team && t.role === "admin"))
      .catch(() => { adminCache.delete(team); return false; });
    adminCache.set(team, p);
  }
  return p;
}

export const teamsApi = {
  list: async (options?: { throwOnError?: boolean }): Promise<Array<{ id: string; name: string; role: string; status: string }>> => {
    try {
      if (accountMode()) {
        const data = await call("/spaces", undefined, undefined, { team: null }) as { teams?: unknown };
        if (!Array.isArray(data.teams)) throw new Error("team_list_unavailable");
        return data.teams;
      }
      if (!WEB) return [];
      const res = await webFetch("/api/teams");
      if (!res.ok) throw new Error("team_list_unavailable");
      const data = await res.json() as { teams?: unknown };
      if (!Array.isArray(data.teams)) throw new Error("team_list_unavailable");
      return data.teams;
    } catch (error) {
      if (options?.throwOnError) throw error;
      return [];
    }
  },
};

export const communitiesApi = {
  list: async (options?: { throwOnError?: boolean }): Promise<Array<{ id: string; name: string; role: string }>> => {
    if (!WEB && !accountMode()) return [];
    try {
      const data = await call("/spaces", undefined, undefined, { team: null }) as { communities?: unknown };
      if (Array.isArray(data.communities)) return data.communities;
      throw new Error("community_list_unavailable");
    } catch (error) {
      if (options?.throwOnError) throw error;
      return [];
    }
  },
};
export const isCommunitySpace = (team: string | null | undefined): boolean => Boolean(team && team.startsWith("community:"));


export function spaceName(): string {
  if (!remote()) return "local";
  return cfg.team || "personal";
}

export const spaceKey = (): string => `${cfg.owner}|${cfg.team || ""}`;

const SPACE_MARK = "vinc.space.written";

export function writeSpaceToAddress(): void {
  const q = new URLSearchParams(location.search);
  const name = spaceName();
  q.set("space", name);
  try { sessionStorage.setItem(SPACE_MARK, name); } catch {} // catch-allow: sessionStorage unavailable or quota exceeded
  history.replaceState(history.state, "",
    location.pathname + "?" + q.toString() + location.hash);
}

export type SpaceAdoption = { refused: "" | "member" | "local" | "missing" | "failed"; name: string };

async function retried<T>(run: () => Promise<T>): Promise<T> {
  try { return await run(); } catch { return run(); }
}

async function findSpace(id: string): Promise<{ id: string; name: string } | null> {
  const want = id.trim().toLowerCase();
  if (isCommunitySpace(want))
    return communityFromAddress(want, await retried(() => communitiesApi.list({ throwOnError: true })));
  const rows = await retried(() => teamsApi.list({ throwOnError: true }));
  const hit = rows.find((t) => t.status === "active" && t.id.toLowerCase() === want);
  return hit ? { id: hit.id, name: hit.name } : null;
}

export async function adoptSpaceFromAddress(): Promise<SpaceAdoption> {
  const raw = (new URLSearchParams(location.search).get("space") || "").trim().toLowerCase();
  let mark = "";
  try { mark = sessionStorage.getItem(SPACE_MARK) || ""; } catch {} // catch-allow: sessionStorage unavailable in restricted context
  let out: SpaceAdoption = { refused: "", name: "" };
  let checked = false;
  try {
    if (raw && raw !== mark && remote() && raw !== spaceName().toLowerCase()) {
      if (raw === "personal") cfg.team = "";
      else if (raw === "local") out.refused = "local";
      else {
        const hit = await findSpace(raw);
        if (hit) { cfg.team = hit.id; cfg.teamName = hit.name; checked = true; }
        else out.refused = "member";
      }
    }
    const saved = cfg.team;
    if (saved && !checked && WEB && !selfHosted()) {
      const name = cfg.teamName;
      const hit = await findSpace(saved);
      if (!hit) { cfg.team = ""; out = { refused: "missing", name }; }
      else if (hit.name && hit.name !== name) cfg.teamName = hit.name;
    }
  } catch {
    out = { refused: "failed", name: cfg.teamName };
  }
  writeSpaceToAddress();
  return out;
}
