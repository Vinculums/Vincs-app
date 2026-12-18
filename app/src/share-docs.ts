export const DOC_MIRROR = "concept:doc.";

export function standaloneDocs(documents: any[] | undefined,
                               refs?: Record<string, string[]>): any[] {
  return (documents || []).filter((d) => refs?.[d?.doc_id]?.length === 0);
}

export function keptDocs(documents: any[] | undefined, excluded: Set<string>,
                         refs?: Record<string, string[]>, kept?: Set<string>,
                         standalone?: Set<string>): any[] {
  const dropped = new Set<string>();
  for (const id of excluded) {
    const at = String(id).indexOf(DOC_MIRROR);
    if (at >= 0) dropped.add(String(id).slice(at + DOC_MIRROR.length));
  }
  const carried = (d: any) => !refs || !kept
    || (refs[d?.doc_id]?.length === 0 && standalone?.has(d?.doc_id))
    || (refs[d?.doc_id] || []).some((id) => kept.has(id));
  return (documents || []).filter((d) => !dropped.has(d?.doc_id) && carried(d));
}
