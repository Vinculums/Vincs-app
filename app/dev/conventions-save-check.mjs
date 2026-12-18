import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdtemp, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, resolve, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(resolve(process.env.VINC_TEST_MODULES || join(root, "package.json")));
const { JSDOM } = require("jsdom"); const esbuild = require("esbuild");
const output = await mkdtemp(join(tmpdir(), "vin357-save-"));
await esbuild.build({ define: { "import.meta.env": "{}" }, stdin: { contents: 'export * from "./conventions"; export { mountTypeReview } from "./type-review"; export { cfg, dataMode, api, teamsApi } from "./api"; export { COPY } from "./copy";',
  resolveDir: join(root, "src"), loader: "ts" }, bundle: true, format: "esm", platform: "browser",
  outfile: join(output, "save.mjs"), loader: { ".css": "empty", ".svg": "text" }, logLevel: "silent" });
esbuild.stop();
const dom = new JSDOM(await readFile(join(root, "index.html"), "utf8"),
  { url: "http://tauri.localhost/#view", pretendToBeVisual: true });
for (const key of ["window", "document", "location", "localStorage", "navigator", "HTMLElement", "Node",
  "Element", "Event", "CustomEvent", "MouseEvent", "KeyboardEvent"])
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
const { cfg, dataMode, api, teamsApi, COPY, mountConventions, mountTypeReview } = await import(pathToFileURL(join(output, "save.mjs")));
dataMode.set("account"); cfg.lang = "en";
const text = "Personal guidance\n<!-- vinc:generated start -->\nGenerated vocabulary\n<!-- vinc:generated end -->\nTail";
api.conventions = async () => ({ executed: true, doc_id: "actual-conventions-id", text });
let writes = [], result = true, finishSave, rebuilds = 0;
api.docPut = async (...args) => { writes.push(args); return result === "defer" ? new Promise(r => { finishSave = r; }) : { executed: result }; };
api.conventionsBuild = async () => { rebuilds++; return { executed: false }; };
let typeCalls = [];
api.types = async (...args) => { typeCalls.push(args); return { types: [
  { name: "skip", kind: "node", status: "proposed", provenance: "ingest_proposed" },
  { name: "Seeded", kind: "node", status: "proposed", provenance: "system_draft" }] }; };
teamsApi.list = async () => [{ id: "t-edit", name: "E", role: "editor", status: "active" },
  { id: "t-view", name: "V", role: "viewer", status: "active" }];
const host = document.createElement("div"), foot = document.createElement("div"), review = document.createElement("div");
document.body.append(host, foot, review);
const reviewButtons = () => [...review.querySelectorAll("[data-act]")].map(b => b.dataset.act);
const reviewText = async () => { await mountTypeReview(review); return review.textContent; };
const sheet = { body: host, foot, close() {} };
const status = () => foot.querySelector("#conv-status").textContent;
const edit = value => { const ta = host.querySelector("#conv-head"); ta.value = value; ta.dispatchEvent(new Event("input", { bubbles: true })); };
async function until(check) { for (let i = 0; i < 100 && !check(); i++) await new Promise(r => setTimeout(r, 10)); assert.ok(check()); }
await mountConventions(host, sheet);
assert.equal(status(), ""); assert.doesNotMatch(host.textContent, /local storage.*desktop app/);
assert.match(host.querySelector("#conv-ratify").textContent, /New types · 1/);
assert.ok(host.querySelector("#conv-open-types")); assert.equal(host.querySelector("#conv-ratify [data-act]"), null);
assert.deepEqual(typeCalls[0], ["proposed"]);
assert.match(await reviewText(), /skip/); assert.doesNotMatch(review.textContent, /Seeded|Only an admin/);
assert.deepEqual(reviewButtons(), ["more"]);
let closed = 0; sheet.close = () => { closed++; };
host.querySelector("#conv-open-types").click(); assert.equal(location.hash, "#home/types/review"); assert.equal(closed, 1);
edit("Edited guidance"); assert.equal(status(), "Unsaved changes");
foot.querySelector("#conv-save").click(); await until(() => status() === "Saved");
assert.equal(writes[0][2], "actual-conventions-id"); assert.match(writes[0][1], /Generated vocabulary/);
assert.equal(host.querySelector("#conv-head").value, "Edited guidance");
result = "defer"; edit("First revision"); foot.querySelector("#conv-save").click();
assert.equal(status(), "Saving…"); assert.ok(foot.querySelector("#conv-rebuild").disabled);
edit("Second revision"); finishSave({ executed: true });
await until(() => !foot.querySelector("#conv-save").disabled);
assert.equal(status(), "Unsaved changes"); assert.match(writes.at(-1)[1], /First revision/);
result = false; foot.querySelector("#conv-save").click(); await until(() => status() === "Could not save");
assert.equal(host.querySelector("#conv-head").value, "Second revision");
foot.querySelector("#conv-rebuild").click(); await until(() => !foot.querySelector("#conv-rebuild").disabled);
assert.equal(rebuilds, 0); assert.equal(status(), "Could not save");
assert.equal(host.querySelector("#conv-head").readOnly, false);
result = true; foot.querySelector("#conv-rebuild").click(); await until(() => rebuilds === 1 && !foot.querySelector("#conv-rebuild").disabled);
assert.equal(status(), "Saved, but could not rebuild. Try again.");
cfg.lang = "ko"; await mountConventions(host, sheet); edit("변경한 안내");
assert.equal(status(), "아직 저장하지 않은 변경이 있어요");
foot.querySelector("#conv-save").click(); await until(() => status() === "저장했어요");
cfg.lang = "en";
for (const team of ["t-edit", "t-view"]) {
  cfg.team = team; await mountConventions(host, sheet);
  assert.match(host.querySelector("#conv-ratify").textContent, /New types · 1/);
  assert.match(await reviewText(), /skip/);
  assert.match(review.textContent, /Only an admin of this space/);
  assert.deepEqual(reviewButtons(), []);
}
assert.match(host.textContent, /Generated vocabulary/); assert.equal(host.querySelector("#conv-head"), null);
cfg.lang = "ko"; await mountConventions(host, sheet);
const ko = COPY.ui.conv;
assert.ok((await reviewText()).includes(ko.adminOnly));
for (const label of [ko.rename, ko.retire]) assert.ok(ko.adminOnly.includes(label), label);
cfg.team = "";
console.log("PASS GRAPH.md: persistent saved/unsaved feedback, generated text preservation, concurrent edit stays dirty, failed save blocks rebuild, failed rebuild is honest, EN/KO; a link from GRAPH.md to the Types screen; proposed types listed on the web, review buttons for admins only.");
dom.window.close(); process.exit(0);
