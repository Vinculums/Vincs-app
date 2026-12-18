import { tintPlan } from "./view-tint";
import type { ThemeMode } from "./theme";

export const TOPIC_TINTS_EVENT = "vinc:lnb-tints";

type Plan = ReturnType<typeof tintPlan>;
let space: string | null = null;
const known = new Set<string>();
const plans = new Map<ThemeMode, Plan>();
let root = "";

const segsOf = (d: string | undefined): string[] => String(d || "").trim().split("/").filter(Boolean);

export function rootTopicOf(domains: Iterable<string | undefined>): string {
  const tops = new Set<string>();
  for (const d of domains) { const s = segsOf(d); if (s.length) tops.add(s[0]); }
  return tops.size === 1 ? [...tops][0] : "";
}

export function addTopics(spaceKey: string, domains: Iterable<string | undefined>): boolean {
  let changed = false;
  if (space !== spaceKey) { changed = known.size > 0; space = spaceKey; known.clear(); }
  for (const d of domains) {
    const s = segsOf(d);
    for (let i = 1; i <= s.length; i++) { const p = s.slice(0, i).join("/"); if (!known.has(p)) { known.add(p); changed = true; } }
  }
  if (!changed) return false;
  plans.clear();
  root = rootTopicOf(known);
  globalThis.dispatchEvent?.(new Event(TOPIC_TINTS_EVENT));
  return true;
}

export function topicTintPlan(mode: ThemeMode): Plan {
  let p = plans.get(mode);
  if (!p) { p = tintPlan([...known], mode); plans.set(mode, p); }
  return p;
}

export function topicTint(domain: string | undefined, mode: ThemeMode): string {
  const s = segsOf(domain);
  if (!s.length || s.join("/") === root) return "";
  const t = topicTintPlan(mode).topics;
  for (let i = s.length; i >= 1; i--) { const c = t.get(s.slice(0, i).join("/")); if (c) return c; }
  return "";
}
