import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdtemp, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, resolve, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(resolve(process.env.VINC_TEST_MODULES || join(root, "package.json")));
const { JSDOM } = require("jsdom"); const esbuild = require("esbuild");
const output = await mkdtemp(join(tmpdir(), "vin912-share-"));
await esbuild.build({ define: { "import.meta.env": "{}" },
  stdin: { contents: 'export * from "./sheets"; export { cfg, dataMode } from "./api";',
    resolveDir: join(root, "src"), loader: "ts" },
  bundle: true, format: "esm", platform: "browser", outfile: join(output, "app.mjs"),
  loader: { ".css": "empty", ".svg": "text" }, logLevel: "silent" });
esbuild.stop();
const dom = new JSDOM(await readFile(join(root, "index.html"), "utf8"),
  { url: "http://tauri.localhost/#view", pretendToBeVisual: true });
for (const key of ["window", "document", "location", "localStorage", "navigator", "HTMLElement", "Node",
  "Element", "Event", "CustomEvent", "MouseEvent", "KeyboardEvent"])
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
globalThis.getComputedStyle = dom.window.getComputedStyle.bind(dom.window);
globalThis.dispatchEvent = dom.window.dispatchEvent.bind(dom.window);
globalThis.addEventListener = dom.window.addEventListener.bind(dom.window);
globalThis.removeEventListener = dom.window.removeEventListener.bind(dom.window);
window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
dom.window.HTMLElement.prototype.animate = () => ({ finished: Promise.resolve(), cancel() {}, reverse() {},
  playState: "finished", playbackRate: 1 });
const { cfg, dataMode, sendSharePick } = await import(pathToFileURL(join(output, "app.mjs")));
dataMode.set("local"); cfg.token = "synthetic"; cfg.base = "http://tauri.localhost";
const calls = [];
globalThis.fetch = async (url, opts = {}) => {
  const path = new URL(url).pathname, method = opts.method || "GET";
  calls.push({ method, path, body: opts.body ? JSON.parse(opts.body) : undefined });
  if (path === "/ingest/pack") return Response.json({ executed: true,
    merged: { nodes: { created: 0, matched: 1 }, edges: { created: 0 } }, id_conflicts: [] });
  return Response.json({});
};
const writes = () => calls.filter((c) => c.method === "POST");
async function until(check, what) {
  for (let n = 0; n < 200; n++) { if (check()) return; await new Promise((r) => setTimeout(r, 10)); }
  assert.ok(check(), `did not settle: ${what}`);
}
const pick = () => ({ filename: "x.vincpack", scopeLabel: "all", keep: 1,
  out: { vinc_pack: 1, manifest: { counts: { concepts: 1 } },
         fragment: { nodes: [{ id: "concept:a", type: "concept", title: "A" }], edges: [] } } });
const closeAll = () => document.querySelectorAll(".sheet-scrim").forEach((s) => s.remove());

for (const [lang, warning, send] of [
  ["en", "Existing items with the same ids in Team A will be replaced.", "Replace and send"],
  ["ko", "Team A에 같은 id로 이미 있는 항목은 모두 바뀌어요", "바꾸고 보내기"]]) {
  cfg.lang = lang; calls.length = 0; closeAll();
  sendSharePick(pick(), { into: { team: "team-a" }, intoLabel: "Team A" });
  await until(() => document.querySelector("#sheet-replace-send"), "confirm step");
  assert.equal(document.querySelector(".sheet-body").textContent.includes(warning), true, `${lang} warning is shown`);
  assert.equal(document.querySelector("#sheet-replace-send").textContent.trim(), send);
  assert.doesNotMatch(document.querySelector(".sheet").textContent, /[–—]/);
  assert.equal(writes().length, 0, "nothing is sent before the confirm");
  document.querySelector("#sheet-replace-send").click();
  await until(() => writes().length === 1, "send");
  assert.equal(writes()[0].path, "/ingest/pack");
  assert.equal(writes()[0].body.import_mode, "replace");
  assert.equal(writes()[0].body.replace_ids, undefined);
}
cfg.lang = "en"; calls.length = 0; closeAll();
sendSharePick(pick(), { into: { team: "team-a" }, intoLabel: "Team A" });
await until(() => document.querySelector("#sheet-replace-send"), "confirm step again");
document.querySelector("#sheet-cancel").click();
await new Promise((r) => setTimeout(r, 30));
assert.equal(writes().length, 0, "cancel sends nothing");
dom.window.close();
console.log("PASS: a team send shows the replace warning first, sends import_mode replace only after the confirm, and cancel sends nothing (EN and KO).");
process.exit(0);
