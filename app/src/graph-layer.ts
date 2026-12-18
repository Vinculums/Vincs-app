export function isDataLayer(id: string, kind: string | undefined): boolean {
  const k = String(kind || "").toLowerCase();
  if (k === "entity") return true;
  return k === "concept" && (id.startsWith("concept:type.") || id.startsWith("concept:relation."));
}
