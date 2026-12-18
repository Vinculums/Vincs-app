export type ForceSide = { id: string; via: string; rule?: string; title?: string };
export type ForceDecision = ForceSide & { inherited?: boolean; valid_from?: string; valid_until?: string;
  subjects?: string[] };
export type ForceOverridden = ForceSide & { by?: string[] };
export type ForceConflict = { subjects?: string[]; rule?: string; reason?: string; sides?: ForceDecision[] };
export type ForcePossible = { subjects?: string[]; sides?: ForceSide[] };
export type DecisionsInForce = {
  as_of?: string; types?: string[]; decisions?: ForceDecision[]; overridden?: ForceOverridden[];
  conflicts?: ForceConflict[]; possible_conflicts?: ForcePossible[]; partial?: boolean;
};
export type TypedLink = { id?: string; title?: string; dir?: string; kind?: string };
export type EntityBrief = {
  node?: { id?: string } | null;
  decisions_in_force?: DecisionsInForce | null;
  type_context?: { typed?: TypedLink[]; partial?: boolean } | null;
};
export type TypeRowLite = { id?: string; name: string; parents?: string[] };

export type EntityCopy = {
  types: string; inheritedTypes: string; noTypes: string; force: string; none: string;
  thisOnly: string; fromType: (t: string) => string; since: (d: string) => string;
  replacedBy: (t: string) => string; conflicts: string;
  conflictReason: (r: string) => string; possible: (n: number) => string; partial: string;
  openType: (t: string) => string;
};

export type TypeChip = { id: string; title: string };
export type DecisionRow = { id: string; title: string; own: boolean; via: string; viaTitle: string;
  since: string; struck: boolean; by: string[] };
export type ConflictRow = { reason: string; titles: string[] };
export type EntityPanel = { types: TypeChip[]; ancestors: TypeChip[]; conflicts: ConflictRow[];
  rows: DecisionRow[]; possible: number; partial: boolean };

const TYPE = "concept:type.";
export const localOf = (id: string) => id.startsWith(TYPE) ? id.slice(TYPE.length) : id.replace(/^[a-z]+:/, "");

export const esc = (s: unknown): string => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" } as Record<string, string>)[c]);

export function ancestorsOf(own: string[], rows: TypeRowLite[]): string[] {
  const byName = new Map(rows.map((r) => [r.name, r]));
  const mine = new Set(own.map(localOf));
  const seen = new Set<string>();
  const out: string[] = [];
  let edge = [...mine];
  while (edge.length) {
    const next: string[] = [];
    for (const n of edge) {
      for (const p of byName.get(n)?.parents || []) {
        if (mine.has(p) || seen.has(p)) continue;
        seen.add(p);
        out.push(p);
        next.push(p);
      }
    }
    edge = next;
  }
  return out.map((n) => byName.get(n)?.id || `${TYPE}${n}`);
}

export function entityPanel(brief: EntityBrief, typeRows: TypeRowLite[] = []): EntityPanel {
  const entity = String(brief.node?.id || "");
  const force = brief.decisions_in_force || {};
  const typed = (brief.type_context?.typed || []).filter((t) => t.dir === "out" && String(t.id || "").startsWith(TYPE));
  const titleOf = new Map<string, string>();
  for (const t of typed) if (t.id) titleOf.set(t.id, t.title || localOf(t.id));
  for (const r of typeRows) if (r.id) titleOf.set(r.id, titleOf.get(r.id) || r.name);
  const typeTitle = (id: string) => titleOf.get(id) || localOf(id);
  const ownTypes = force.types?.length ? force.types : [...new Set(typed.map((t) => String(t.id)))];
  const ancestors = ancestorsOf(ownTypes, typeRows);

  const decTitle = new Map<string, string>();
  const note = (d: { id?: string; title?: string } | undefined) => {
    if (d?.id && d.title && !decTitle.has(d.id)) decTitle.set(d.id, d.title);
  };
  (force.decisions || []).forEach(note);
  (force.overridden || []).forEach(note);
  for (const c of force.conflicts || []) (c.sides || []).forEach(note);
  const dTitle = (id: string) => decTitle.get(id) || localOf(id);
  const isOwn = (via: string) => !!entity && via === entity;

  const row = (d: ForceDecision | ForceOverridden, struck: boolean): DecisionRow => ({
    id: d.id, title: dTitle(d.id), own: isOwn(d.via), via: d.via, viaTitle: typeTitle(d.via),
    since: struck ? "" : String((d as ForceDecision).valid_from || "").slice(0, 10), struck,
    by: struck ? ((d as ForceOverridden).by || []).map(dTitle) : [],
  });
  const rows = [...(force.decisions || []).map((d) => row(d, false)),
                ...(force.overridden || []).map((d) => row(d, true))];
  return {
    types: ownTypes.map((id) => ({ id, title: typeTitle(id) })),
    ancestors: ancestors.map((id) => ({ id, title: typeTitle(id) })),
    conflicts: (force.conflicts || []).map((c) => ({ reason: String(c.reason || ""),
      titles: (c.sides || []).map((s) => dTitle(s.id)) })),
    rows,
    possible: (force.possible_conflicts || []).length,
    partial: !!force.partial || !!brief.type_context?.partial,
  };
}

export function entityPanelHTML(m: EntityPanel, C: EntityCopy, typeHref: (id: string) => string): string {
  const chip = (t: TypeChip, up: boolean) => `<a class="ef-chip${up ? " ef-chip-up" : ""}" href="${
    esc(typeHref(t.id))}" data-type="${esc(t.id)}" title="${esc(C.openType(t.title))}">${esc(t.title)}</a>`;
  const chips = m.types.length || m.ancestors.length
    ? `<div class="ef-chips">${m.types.map((t) => chip(t, false)).join("")}${m.ancestors.length
      ? `<span class="ef-sep" aria-hidden="true">›</span><span class="ef-up" role="group" aria-label="${
        esc(C.inheritedTypes)}">${m.ancestors.map((t) => chip(t, true)).join("")}</span>` : ""}</div>`
    : `<p class="hint">${esc(C.noTypes)}</p>`;
  const conflicts = m.conflicts.length ? `<div class="ef-conflicts">
      <p class="ef-conflict-head">${esc(C.conflicts)}</p>
      <ul class="ef-list">${m.conflicts.map((c) => `<li class="ef-conflict" data-reason="${esc(c.reason)}">
        <span class="ef-title">${c.titles.map(esc).join(" · ")}</span>
        <span class="ef-src">${esc(C.conflictReason(c.reason))}</span></li>`).join("")}</ul></div>` : "";
  const src = (r: DecisionRow) => {
    const tag = r.own ? `<span class="ef-tag ef-own">${esc(C.thisOnly)}</span>`
      : `<span class="ef-tag">${esc(C.fromType(r.viaTitle))}</span>`;
    const tail = r.struck ? ` <span>${esc(C.replacedBy(r.by.join(", ")))}</span>`
      : r.since ? ` <span>${esc(C.since(r.since))}</span>` : "";
    return `<span class="ef-src">${tag}${tail}</span>`;
  };
  const list = m.rows.length ? `<ul class="ef-list">${m.rows.map((r) => `<li class="ef-dec${
    r.struck ? " ef-struck" : ""}" data-id="${esc(r.id)}">${r.struck
      ? `<s class="ef-title">${esc(r.title)}</s>` : `<span class="ef-title">${esc(r.title)}</span>`}${src(r)}</li>`).join("")}</ul>`
    : m.conflicts.length ? "" : `<p class="hint">${esc(C.none)}</p>`;
  return `<section class="entity-force">
    <h3 class="hint rail-sec">${esc(C.types)}</h3>
    ${chips}
    <h3 class="hint rail-sec">${esc(C.force)}</h3>
    ${conflicts}${list}
    ${m.possible ? `<p class="hint ef-possible">${esc(C.possible(m.possible))}</p>` : ""}
    ${m.partial ? `<p class="hint ef-partial">${esc(C.partial)}</p>` : ""}
  </section>`;
}
