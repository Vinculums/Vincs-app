export async function shareMerges(
  nodes: { id: string; title?: string }[],
  read: (id: string) => Promise<{ executed: boolean; title?: string; note?: string }>,
): Promise<{ id: string; title: string }[]> {
  const unique = [...new Map(nodes.map((n) => [n.id, n])).values()];
  const matches: { id: string; title: string }[] = [];
  for (let i = 0; i < unique.length; i += 4) {
    const rows = await Promise.all(unique.slice(i, i + 4).map(async (n) => {
      const r = await read(n.id);
      if (r.executed === true) return { id: n.id, title: r.title || n.title || n.id };
      if (r.executed === false && r.note === `unknown node: ${n.id}`) return null;
      throw new Error("destination inspection failed");
    }));
    matches.push(...rows.filter((r) => r !== null));
  }
  return matches;
}
