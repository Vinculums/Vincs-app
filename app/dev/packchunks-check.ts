import assert from "node:assert/strict";
import { chunkPack, DOC_CHUNK_BYTES } from "../src/packchunks.ts";

const node = (i: number) => ({ id: `concept:n${i}`, type: "concept", title: "가".repeat(40) });
const edge = (i: number) => ({ from: `concept:n${i}`, to: `concept:n${i + 1}`, type: "relates_to" });
const doc = (i: number, len = 50) => ({ doc_id: `d${i}`, title: `d${i}`, text: "x".repeat(len) });
const pack = {
  vinc_pack: 1, manifest: { counts: { concepts: 30 } },
  fragment: { nodes: Array.from({ length: 30 }, (_, i) => node(i)),
              edges: Array.from({ length: 29 }, (_, i) => edge(i)) },
  documents: [doc(0), doc(1, 5000), doc(2)],
};

const LIMIT = 1000;
const { chunks, tooBig } = chunkPack(pack, LIMIT);

const order = chunks.map((c) => c.stage);
assert.deepEqual(order, [...order].sort((a, b) =>
  ["nodes", "edges", "documents"].indexOf(a) - ["nodes", "edges", "documents"].indexOf(b)));
assert.ok(order.filter((s) => s === "nodes").length > 1, "노드가 여러 조각으로 나뉘어야 한다");

const all = (stage: string, key: "nodes" | "edges" | "documents") => chunks
  .filter((c) => c.stage === stage)
  .flatMap((c: any) => key === "documents" ? c.pack.documents : c.pack.fragment[key]);
assert.deepEqual(all("nodes", "nodes"), pack.fragment.nodes);
assert.deepEqual(all("edges", "edges"), pack.fragment.edges);
assert.deepEqual(all("documents", "documents").map((d: any) => d.doc_id), ["d0", "d2"]);
assert.equal(tooBig, 1);

for (const c of chunks as any[]) {
  assert.equal(c.pack.vinc_pack, 1);
  assert.equal(c.count, c.stage === "documents" ? c.pack.documents.length
                        : c.pack.fragment[c.stage].length);
  if (c.stage !== "nodes") assert.equal(c.pack.fragment.nodes.length, 0);
  if (c.stage !== "edges") assert.equal(c.pack.fragment.edges.length, 0);
  const items = c.stage === "documents" ? c.pack.documents : c.pack.fragment[c.stage];
  assert.ok(Buffer.byteLength(JSON.stringify(items)) <= LIMIT + 2);
}

{
  const big = {
    vinc_pack: 1, manifest: {}, fragment: { nodes: [], edges: [] },
    documents: Array.from({ length: 12 },
      (_, i) => ({ doc_id: `b${i}`, title: "t", text: "y".repeat(300 * 1024) })),
  };
  const r = chunkPack(big);
  assert.equal(r.chunks.length, 6);
  assert.equal(r.tooBig, 0);
  for (const c of r.chunks as any[])
    assert.ok(Buffer.byteLength(JSON.stringify(c.pack.documents)) <= DOC_CHUNK_BYTES + 2);
}

assert.deepEqual(chunkPack({ vinc_pack: 1 }).chunks, []);

console.log(`ok · ${chunks.length} chunks, ${tooBig} too big`);
