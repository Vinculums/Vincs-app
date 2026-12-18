import type { ThemeMode } from "./theme";
import { topicTint } from "./topic-tint-table";
import { modeOf, navState, scopeDomains, topicOf } from "./nav-state";

export const KEY_OLD_KIND = "vinc.shell.lnb.kind";

type LnbState = {
  expanded: Set<string>;
  seenDefault: Set<string>;
};

export const st: LnbState = {
  expanded: new Set<string>(),
  seenDefault: new Set<string>(),
};

export const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T | null;

export const themeMode = (): ThemeMode =>
  document.documentElement.dataset.theme === "dark" ? "dark" : "light";
export const tintStyle = (domain: string): string => {
  const c = topicTint(domain, themeMode());
  return c ? `;--tint:${c}` : "";
};

export function dropOldKind(store: Pick<Storage, "removeItem">): void {
  try { store.removeItem(KEY_OLD_KIND); } catch { return; }
}

export const lnbTopic = (): string => modeOf(location.hash) === "agents" ? "" : topicOf(navState().scope);
export const lnbScopeSize = (): number => modeOf(location.hash) === "agents" ? 0 : scopeDomains(navState().scope).length;
