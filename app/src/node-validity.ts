export type Validity = { valid_until?: string; props?: Record<string, unknown> | null };

export function localToday(d: Date = new Date()): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

export function isHistorical(n: Validity, today: string): boolean {
  const until = n.valid_until || (typeof n.props?.valid_until === "string" ? n.props.valid_until : "");
  if (until && until <= today) return true;
  const next = n.props?.superseded_by;
  return typeof next === "string" && next.trim() !== "";
}

export type Claim = Validity & { id: string; kind?: string; valid_from?: string };

export function conflictIds(nodes: Claim[], today: string): Set<string> {
  const key = (n: Claim): string | null => {
    const p = n.props || {};
    if (!p.entity || !p.predicate || p.scope === undefined || p.scope === null) return null;
    return JSON.stringify([n.kind || n.id.split(":")[0], p.entity, p.predicate, p.scope]);
  };
  const span = (n: Claim): [string, string] => {
    const p = n.props || {};
    const from = n.valid_from || (typeof p.valid_from === "string" ? p.valid_from : "") || "";
    const until = n.valid_until || (typeof p.valid_until === "string" ? p.valid_until : "") || "";
    return [from || "0000", until || "9999"];
  };
  const groups = new Map<string, Claim[]>();
  for (const n of nodes) {
    const k = key(n);
    if (!k || isHistorical(n, today) || !("value" in (n.props || {}))) continue;
    const g = groups.get(k);
    if (g) g.push(n); else groups.set(k, [n]);
  }
  const out = new Set<string>();
  for (const g of groups.values()) {
    for (let i = 0; i < g.length; i++) for (let j = i + 1; j < g.length; j++) {
      const a = g[i], b = g[j];
      if (JSON.stringify(a.props!.value) === JSON.stringify(b.props!.value)) continue;
      const [af, au] = span(a), [bf, bu] = span(b);
      if (af < bu && bf < au) { out.add(a.id); out.add(b.id); }
    }
  }
  return out;
}
