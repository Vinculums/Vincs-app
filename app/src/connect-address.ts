export type ConnectMode = "hosted" | "local";

export function connectMode(inShell: boolean, account: boolean): ConnectMode {
  return inShell && !account ? "local" : "hosted";
}

export function spaceMcpAddress(base: string, team: string): string {
  if (!team || team.startsWith("community:")) return base;
  return base.replace(/\/mcp$/, `/t/${encodeURIComponent(team)}/mcp`);
}

export function guideLinks(mode: ConnectMode, team: string): { key: string; href: string }[] {
  const out = [{ key: "mcp", href: "https://vincs.io/docs/mcp/" }];
  if (mode === "local") out.push({ key: "desktop", href: "https://vincs.io/docs/mcp/#desktop" });
  else out.push({ key: "signIn", href: "https://vincs.io/docs/mcp/sign-in/" });
  if (team && !team.startsWith("community:")) out.push({ key: "team", href: "https://vincs.io/docs/mcp/#team" });
  out.push({ key: "markdown", href: "https://vincs.io/docs/cli/commands/#markdown" });
  return out;
}
