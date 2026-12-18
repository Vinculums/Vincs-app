export type SpaceKind = "personal" | "team" | "community";
export type RowState = "active" | "pending" | "suspended";
export type SpaceRow = { id: string; name: string; state: RowState; current: boolean; unified?: true };
type TeamRow = { id: string; name: string; status: string };
type CommunityRow = { id: string; name: string; role?: string };

export type SpaceDeps = {
  cfg: { team: string | null; teamName?: string };
  teamsApi: { list: (opts: { throwOnError: true }) => Promise<TeamRow[]> };
  communitiesApi: { list: () => Promise<CommunityRow[]> };
  unifiedName?: string;
  isCommunitySpace: (team: string | null | undefined) => boolean;
  retainBeforeSwitch: () => Promise<unknown>;
  reload: () => void;
  ensureTeam?: (team: string, name: string) => Promise<boolean>;
};

type Teams = { load: "loading" } | { load: "failed" } | { load: "ok"; rows: SpaceRow[] };
export type SpaceModel = {
  kind: SpaceKind; teams: Teams; communities: SpaceRow[] | null; busy: boolean;
};

const SHOWN: RowState[] = ["active", "pending", "suspended"];

export function kindOf(team: string | null | undefined, isCommunity: SpaceDeps["isCommunitySpace"]): SpaceKind {
  if (!team) return "personal";
  return isCommunity(team) ? "community" : "team";
}

export function teamRows(rows: TeamRow[], current: string): SpaceRow[] {
  return rows.filter((t) => (SHOWN as string[]).includes(t.status)).map((t) => ({
    id: t.id, name: t.name, state: t.status as RowState,
    current: t.status === "active" && t.id === current }));
}

export function unifiedCommunityId(rows: CommunityRow[]): string {
  const reader = rows.find((r) => r.role === "reader");
  if (reader) return reader.id;
  return rows.length === 1 && rows[0].role === "operator" ? rows[0].id : "";
}

export function communityRows(rows: CommunityRow[], current: string, unifiedName = ""): SpaceRow[] {
  const unified = unifiedCommunityId(rows);
  return rows.map((c) => unified && c.id === unified
    ? { id: c.id, name: unifiedName || c.name, state: "active" as const, current: c.id === current, unified: true as const }
    : { id: c.id, name: c.name, state: "active" as const, current: c.id === current });
}

export function communityFromAddress(raw: string, rows: CommunityRow[]): { id: string; name: string } | null {
  const want = raw.trim().toLowerCase();
  const hit = want ? rows.find((r) => r.id.toLowerCase() === want) : undefined;
  return hit ? { id: hit.id, name: hit.name } : null;
}

export function createSpacePicker(d: SpaceDeps) {
  const now = () => d.cfg.team || "";
  const model: SpaceModel = { kind: kindOf(d.cfg.team, d.isCommunitySpace),
    teams: { load: "loading" }, communities: null, busy: false };

  const rows = (kind: SpaceKind = model.kind): SpaceRow[] => {
    if (kind === "personal") return [{ id: "", name: "", state: "active", current: !now() }];
    if (kind === "team") return model.teams.load === "ok" ? model.teams.rows : [];
    return model.communities || [];
  };

  return {
    model, rows,
    async load(): Promise<void> {
      const [teams, communities] = await Promise.allSettled([
        d.teamsApi.list({ throwOnError: true }), d.communitiesApi.list()]);
      model.teams = teams.status === "fulfilled"
        ? { load: "ok", rows: teamRows(teams.value, now()) } : { load: "failed" };
      model.communities = communities.status === "fulfilled" ? communityRows(communities.value, now(), d.unifiedName) : [];
      const kind = kindOf(d.cfg.team, d.isCommunitySpace);
      const here = kind === "personal" ? undefined : rows(kind).find((r) => r.current);
      if (here && here.name && d.cfg.teamName !== here.name) d.cfg.teamName = here.name;
    },
    setKind(kind: SpaceKind): void { if (!model.busy) model.kind = kind; },
    async choose(id: string, repaint: () => void = () => {}): Promise<boolean> {
      if (model.busy) return false;
      const row = rows().find((r) => r.id === id);
      if (!row || row.state !== "active" || row.current) return false;
      model.busy = true;
      repaint();
      if (model.kind === "team" && d.ensureTeam && !await d.ensureTeam(id, row.name).catch(() => false)) {
        model.busy = false; repaint();
        return false;
      }
      await d.retainBeforeSwitch().catch(() => false);
      d.cfg.team = id;
      d.cfg.teamName = row.name;
      d.reload();
      return true;
    },
  };
}

export type CurrentSpace = { kind: SpaceKind; id: string; name: string; readOnly: boolean };

export function currentSpace(model: SpaceModel, team: string | null, remembered: string,
                             isCommunity: SpaceDeps["isCommunitySpace"]): CurrentSpace {
  const id = team || "";
  const kind = kindOf(id, isCommunity);
  if (kind === "personal") return { kind, id, name: "", readOnly: false };
  const listed = kind === "team" ? (model.teams.load === "ok" ? model.teams.rows : []) : model.communities || [];
  const name = listed.find((r) => r.id === id)?.name || remembered || "";
  return { kind, id, name, readOnly: kind === "community" };
}

export const FIND_AT = 8;

export type MenuView = {
  find: boolean;
  personal: boolean;
  teams: { state: "loading" | "failed" | "none" | "ok"; rows: SpaceRow[] };
  communities: SpaceRow[];
  unified: boolean;
  empty: boolean;
  foot: "readOnly" | "activation" | "";
};

export function menuView(model: SpaceModel, query: string, personalName: string, here: SpaceKind): MenuView {
  const q = query.trim().toLowerCase();
  const hit = (name: string) => !q || name.toLowerCase().includes(q);
  const listed = model.teams.load === "ok" ? model.teams.rows : [];
  const all = model.communities || [];
  const find = 1 + listed.length + all.length > FIND_AT;
  const personal = hit(personalName);
  const state = model.teams.load === "ok" ? (listed.length || q ? "ok" : "none") : model.teams.load;
  const teams = { state, rows: listed.filter((r) => hit(r.name)) } as MenuView["teams"];
  const communities = all.filter((r) => hit(r.name));
  const unified = all.length === 1 && Boolean(all[0].unified);
  const empty = !personal && state !== "failed" && state !== "loading" && !teams.rows.length && !communities.length;
  const foot = here === "community" ? "readOnly"
    : !q && listed.some((t) => t.state !== "active") ? "activation" : "";
  return { find, personal, teams, communities, unified, empty, foot };
}
