import { loadedView } from "./lazy-view";
import { repaintLnb } from "./lnb";

export const THEME_KEY = "vinc.theme";
export const SITE_THEME_KEY = "vinc.site.theme.v3";
export type ThemeChoice = "light" | "dark" | "auto";

type Store = Pick<Storage, "getItem" | "setItem">;

function valid(v: string | null): ThemeChoice | null {
  return v === "light" || v === "dark" || v === "auto" ? v : null;
}

export function readTheme(store: Store, web: boolean): ThemeChoice {
  try {
    return valid(store.getItem(THEME_KEY))
      || (web ? valid(store.getItem(SITE_THEME_KEY)) : null) || "light";
  } catch { return "light"; }
}

export function resolveTheme(pref: ThemeChoice, prefersDark: boolean): "light" | "dark" {
  return pref === "dark" || (pref === "auto" && prefersDark) ? "dark" : "light";
}

export function writeTheme(store: Store, web: boolean, choice: ThemeChoice) {
  try {
    store.setItem(THEME_KEY, choice);
    if (web) store.setItem(SITE_THEME_KEY, choice);
  } catch {} // catch-allow: storage unavailable or quota exceeded
}

function isWeb() { return document.documentElement.dataset.skin === "web"; }

export function storedTheme(): ThemeChoice {
  return readTheme(localStorage, isWeb());
}

export function applyTheme() {
  const pref = readTheme(localStorage, isWeb());
  document.documentElement.dataset.theme = resolveTheme(pref,
    window.matchMedia("(prefers-color-scheme: dark)").matches);
  loadedView()?.repaintView();
  repaintLnb();
}

export function chooseTheme(choice: string) {
  const c = valid(choice);
  if (!c) return;
  writeTheme(localStorage, isWeb(), c);
  applyTheme();
}
