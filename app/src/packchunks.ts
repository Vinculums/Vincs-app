const CHUNK_BYTES = 3 * 1024 * 1024;

export const DOC_CHUNK_BYTES = 768 * 1024;

type Stage = "nodes" | "edges" | "documents";
export type StageCounts = Record<Stage, number>;
export type Chunk = { stage: Stage; count: number; pack: Record<string, unknown> };

const enc = new TextEncoder();
const bytesOf = (x: unknown) => enc.encode(JSON.stringify(x)).length;

export function chunkPack(pack: any, limit = CHUNK_BYTES): { chunks: Chunk[]; tooBig: number } {
  const head = { vinc_pack: pack?.vinc_pack, manifest: pack?.manifest };
  const chunks: Chunk[] = [];
  let tooBig = 0;
  const cut = (stage: Stage, items: unknown[],
               wrap: (xs: unknown[]) => Record<string, unknown>, cap = limit) => {
    let cur: unknown[] = [];
    let size = 0;
    const flush = () => {
      if (cur.length) chunks.push({ stage, count: cur.length, pack: { ...head, ...wrap(cur) } });
      cur = [];
      size = 0;
    };
    for (const it of items) {
      const n = bytesOf(it) + 1;
      if (n > cap) { tooBig++; continue; }
      if (size + n > cap) flush();
      cur.push(it);
      size += n;
    }
    flush();
  };
  const f = pack?.fragment || {};
  cut("nodes", f.nodes || [], (xs) => ({ fragment: { nodes: xs, edges: [] } }));
  cut("edges", f.edges || [], (xs) => ({ fragment: { nodes: [], edges: xs } }));
  cut("documents", pack?.documents || [],
      (xs) => ({ fragment: { nodes: [], edges: [] }, documents: xs }),
      Math.min(limit, DOC_CHUNK_BYTES));
  return { chunks, tooBig };
}
