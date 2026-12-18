export type Spot = { nodes: Set<string>; edges: Set<string> };

type E = { source: string; target: string; type: string };

export const edgeKey = (e: E): string => `${e.source}\u0000${e.target}\u0000${e.type}`;

const UPSTREAM_REVERSED: readonly string[] = ["DERIVES_FROM", "INHERITS_FROM"];

export function spotOf(sel: E[], seed?: string): Spot {
  const nodes = new Set<string>();
  const edges = new Set<string>();
  if (seed) nodes.add(seed);
  for (const e of sel) {
    nodes.add(e.source);
    nodes.add(e.target);
    edges.add(edgeKey(e));
  }
  return { nodes, edges };
}

export function causalCone(es: E[], seed: string, dir: "past" | "future"): E[] {
  const step = new Map<string, { e: E; to: string }[]>();
  for (const e of es) {
    const rev = UPSTREAM_REVERSED.includes(e.type);
    const up = rev ? e.target : e.source;
    const down = rev ? e.source : e.target;
    const from = dir === "past" ? down : up;
    const to = dir === "past" ? up : down;
    const bucket = step.get(from);
    if (bucket) bucket.push({ e, to });
    else step.set(from, [{ e, to }]);
  }
  const seen = new Set<string>([seed]);
  const queue = [seed];
  const out: E[] = [];
  for (let i = 0; i < queue.length; i++) {
    for (const hop of step.get(queue[i]) || []) {
      out.push(hop.e);
      if (!seen.has(hop.to)) {
        seen.add(hop.to);
        queue.push(hop.to);
      }
    }
  }
  return out;
}
