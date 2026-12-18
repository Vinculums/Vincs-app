export function keywordOnly(arms: unknown): boolean {
  const parts = String(arms || "").split("+");
  return parts.includes("fts") && !parts.includes("vector");
}
