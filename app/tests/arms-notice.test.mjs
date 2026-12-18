import test from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const result = await build({ entryPoints: [fileURLToPath(new URL("../src/search-arms.ts", import.meta.url))],
  bundle: true, platform: "node", format: "esm", write: false });
const { keywordOnly } = await import(
  `data:text/javascript;base64,${Buffer.from(result.outputFiles[0].text).toString("base64")}`);

test("keyword only means the vector arm is absent, whatever other arms ran", () => {
  assert.equal(keywordOnly("fts"), true);
  assert.equal(keywordOnly("fts+exact"), true);
  assert.equal(keywordOnly("fts+vector"), false);
  assert.equal(keywordOnly("fts+vector+exact"), false);
  assert.equal(keywordOnly("none"), false);
  assert.equal(keywordOnly(undefined), false);
});
