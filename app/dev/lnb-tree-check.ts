import assert from "node:assert/strict";
import { applyDefaults, defaultOpenPaths, foldsOwnRows, ownKey, type PathNode } from "../src/lnb-tree.ts";

const n = (path: string, ...kids: PathNode[]): PathNode => ({ path, kids });
const tops = [
  n("vinc",
    n("vinc/design", n("vinc/design/surfaces"), n("vinc/design/view")),
    n("vinc/engineering", n("vinc/engineering/mcp-server", n("vinc/engineering/mcp-server/directory"))),
    n("vinc/agent")),
  n("art"),
];

assert.deepEqual(defaultOpenPaths(tops), ["vinc"]);
assert.deepEqual(defaultOpenPaths(tops, 2), ["vinc", "vinc/design", "vinc/engineering"]);

const expanded = new Set<string>();
const seen = new Set<string>();
assert.equal(applyDefaults(tops, expanded, seen), 1);
assert.deepEqual([...expanded].sort(), ["vinc"]);

expanded.delete("vinc");
assert.equal(applyDefaults(tops, expanded, seen), 0);
assert.ok(!expanded.has("vinc"));

const later = [...tops, n("physics", n("physics/quantum"))];
assert.equal(applyDefaults(later, expanded, seen), 1);
assert.ok(expanded.has("physics"));

assert.equal(foldsOwnRows(tops[0]), true);
assert.equal(foldsOwnRows(n("art")), false);
assert.equal(ownKey("vinc/design"), "own:vinc/design");

console.log("lnb-tree-check: ok");
