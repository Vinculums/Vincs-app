export function areaKeys(domains: string[]): string[] {
  const parts = domains.map(d => d ? d.split("/") : []);
  let common = parts.length ? Math.min(...parts.map(p => p.length)) : 0;
  for (let i = 0; i < common; i++) if (parts.some(p => p[i] !== parts[0][i])) { common = i; break; }
  return parts.map(p => p.slice(common, common + 1).join("/"));
}
