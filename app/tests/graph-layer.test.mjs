import test from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const source = async (entry) => {
  const result = await build({ entryPoints: [fileURLToPath(new URL(entry, import.meta.url))],
    bundle: true, platform: "node", format: "esm", write: false, loader: { ".json": "json" } });
  return import(`data:text/javascript;base64,${Buffer.from(result.outputFiles[0].text).toString("base64")}`);
};
const { isDataLayer } = await source("../src/graph-layer.ts");
const { dialDataFrom } = await source("../src/surfaces/view-dial-data.ts");
const { shape } = await source("../src/surfaces/view-compass-shapes.ts");
const { dialModel } = await source("../src/surfaces/view-dial-model.ts");
const { followTarget } = await source("../src/surfaces/view-dial-follow.ts");
const { neighbours } = await source("../src/surfaces/view-dial-scene.ts");

test("the data layer is entities plus type and relation definitions", () => {
  assert.equal(isDataLayer("entity:acme", "entity"), true);
  assert.equal(isDataLayer("concept:type.person", "concept"), true);
  assert.equal(isDataLayer("concept:relation.works-at", "concept"), true);
  assert.equal(isDataLayer("concept:typed-thing", "concept"), false);
  assert.equal(isDataLayer("concept:type.x", "decision"), false);
  assert.equal(isDataLayer("decision:a", "decision"), false);
});

test("there is no layer switch: every node and edge reaches the dial", () => {
  const all = [{ id: "entity:a", kind: "entity", label: "A" }, { id: "concept:type.t", kind: "concept", label: "T" }, { id: "concept:w", kind: "concept", label: "W" }];
  const edges = [{ source: "entity:a", target: "concept:type.t", type: "RELATED_TO" }, { source: "entity:a", target: "concept:w", type: "RELATED_TO" }];
  const d = dialDataFrom(all, edges);
  assert.deepEqual(d.nodes.map((n) => n.id), ["entity:a", "concept:type.t", "concept:w"]);
  assert.equal(d.edges.length, 2);
});

test("data-layer nodes are drawn as rounded squares and keep their kind", () => {
  const d = dialDataFrom([{ id: "entity:a", kind: "entity", label: "A" }, { id: "concept:w", kind: "concept", label: "W" }], []);
  const [ent, work] = d.nodes;
  assert.equal(ent.k, "entity");
  assert.equal(ent.dl, true);
  assert.equal(work.dl, undefined);
  assert.match(shape("datum", 0, 0, 6, "red"), /^<rect class="shape"[^>]*rx="2.7"/);
  assert.match(shape("entity", 0, 0, 6, "red"), /^<rect class="shape"[^>]*rx="2.7"/);
  assert.match(shape("concept", 0, 0, 6, "red"), /^<circle/);
});

test("lowercase about attaches to entities and named entity relations count for ranking", () => {
  const data = dialDataFrom(
    [
      { id: "decision:d1", kind: "decision", label: "Policy" },
      { id: "concept:type.model", kind: "concept", label: "Model" },
      { id: "entity:a", kind: "entity", label: "Alpha", types: ["model"] },
      { id: "entity:b", kind: "entity", label: "Beta", types: ["model"] },
      { id: "entity:c", kind: "entity", label: "Gamma", types: ["model"] },
    ],
    [
      { source: "decision:d1", target: "entity:b", type: "about" },
      { source: "entity:c", target: "entity:a", type: "fine_tuned_from" },
      { source: "entity:c", target: "entity:b", type: "made_by" },
    ],
  );
  const m = dialModel(data);
  const p = followTarget(m, "decision:d1");
  assert.equal(p?.ent, "entity:b");
  const nbs = neighbours(
    m,
    "decision:d1",
    { asOf: "2099-01-01", basis: "valid" },
    { about: "about", attached: "att", attachedDer: "attd", supersedes: "sup", derives: "der", related: "rel", first: "pre", returns: "ret", types: "ty", subclass: "sub" },
  );
  assert.equal(nbs.find((x) => x.id === "entity:b")?.ty, "ABOUT");
  assert.deepEqual(m.members.get("concept:type.model")?.map((n) => n.id), ["entity:b", "entity:c", "entity:a"]);
});
