export const DEFAULT_OPEN_DEPTH = 1;

export type PathNode = { path: string; kids: PathNode[] };

export function defaultOpenPaths(tops: PathNode[], depth = DEFAULT_OPEN_DEPTH): string[] {
  const out: string[] = [];
  const walk = (n: PathNode, level: number) => {
    if (level > depth || n.kids.length === 0) return;
    out.push(n.path);
    for (const k of n.kids) walk(k, level + 1);
  };
  for (const t of tops) walk(t, 1);
  return out;
}

export function applyDefaults(tops: PathNode[], expanded: Set<string>, seen: Set<string>,
                              depth = DEFAULT_OPEN_DEPTH): number {
  let added = 0;
  for (const p of defaultOpenPaths(tops, depth)) {
    if (seen.has(p)) continue;
    seen.add(p);
    if (!expanded.has(p)) { expanded.add(p); added++; }
  }
  return added;
}

export const foldsOwnRows = (n: { kids: unknown[] }): boolean => n.kids.length > 0;

export const ownKey = (path: string): string => `own:${path}`;

