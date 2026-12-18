const PRODUCT = "Vinc";
let base = "";

export function setBaseTitle(title: string): void {
  base = title;
  document.title = title;
}

export function pageTitleOf(parts: { focus?: string | null; scope?: string | null; graph: string }): string {
  const scope = (parts.scope || "").split(",").filter(Boolean).map((d) => d.split("/").join(" / ")).join(", ");
  return `${parts.focus || scope || parts.graph} · ${PRODUCT}`;
}

export function setPageTitle(title: string | null): void {
  document.title = title || base;
}
