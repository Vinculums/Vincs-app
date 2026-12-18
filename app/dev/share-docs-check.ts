import assert from "node:assert/strict";
import { keptDocs, standaloneDocs } from "../src/share-docs.ts";

const doc = (id: string) => ({ doc_id: id, title: id, text: "x" });
const docs = [doc("d1"), doc("d2"), doc("d3")];
const refs = { d1: ["concept:a", "concept:b"], d2: ["concept:b"], d3: ["concept:doc.d3"] };
const ids = ["concept:a", "concept:b", "concept:doc.d3"];
const pick = (off: string[], r: Record<string, string[]> | null = refs) => {
  const excluded = new Set(off);
  const kept = new Set(ids.filter((i) => !excluded.has(i)));
  return keptDocs(docs, excluded, r ?? undefined, kept).map((d) => d.doc_id);
};

assert.deepEqual(pick([]), ["d1", "d2", "d3"]);
assert.deepEqual(pick(ids), []);
assert.deepEqual(pick(["concept:b"]), ["d1", "d3"]);
assert.deepEqual(pick(["concept:a"]), ["d1", "d2", "d3"]);
assert.deepEqual(pick(["concept:doc.d3"]), ["d1", "d2"]);
assert.deepEqual(
  keptDocs(docs, new Set(["concept:doc.d1"]), refs, new Set(["concept:a", "concept:b"]))
    .map((d) => d.doc_id), ["d2"]);
assert.deepEqual(
  keptDocs(docs, new Set(["user:x\u001fconcept:doc.d2"]), undefined, undefined)
    .map((d) => d.doc_id), ["d1", "d3"]);
assert.deepEqual(pick(ids, null), ["d1", "d2"]);
assert.deepEqual(keptDocs([doc("d9")], new Set(), refs, new Set(ids)), []);

const allDocs = [...docs, doc("d4")];
const allRefs = { ...refs, d4: [] };
assert.deepEqual(standaloneDocs(allDocs, allRefs).map((d) => d.doc_id), ["d4"]);
assert.deepEqual(standaloneDocs(allDocs, undefined), []);
assert.deepEqual(standaloneDocs([doc("d9")], allRefs), []);
assert.deepEqual(keptDocs(allDocs, new Set(), allRefs, new Set(ids), new Set(["d4"]))
  .map((d) => d.doc_id), ["d1", "d2", "d3", "d4"]);
assert.deepEqual(keptDocs(allDocs, new Set(ids), allRefs, new Set(), new Set(["d4"]))
  .map((d) => d.doc_id), ["d4"]);
assert.deepEqual(keptDocs(allDocs, new Set(ids), allRefs, new Set(), new Set()), []);
assert.deepEqual(keptDocs(allDocs, new Set(), allRefs, new Set(ids), new Set())
  .map((d) => d.doc_id), ["d1", "d2", "d3"]);

console.log("share-docs-check: ok");
