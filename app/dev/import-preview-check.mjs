import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdtemp, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, resolve, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(resolve(process.env.VINC_TEST_MODULES || join(root, "package.json")));
const { JSDOM } = require("jsdom"); const esbuild = require("esbuild");
const output = await mkdtemp(join(tmpdir(), "vin912-preview-"));
await esbuild.build({ define: { "import.meta.env": "{}" },
  stdin: { contents: 'export * from "./sheets"; export * from "./surfaces/intake"; export * from "./import-ties-view"; export { cfg, dataMode, teamsApi } from "./api";',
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
const app = await import(pathToFileURL(join(output, "app.mjs")));
const { cfg, dataMode, teamsApi, openImportFiles, renderIntake, mountTies } = app;
dataMode.set("local"); cfg.token = "synthetic"; cfg.base = "http://tauri.localhost"; cfg.lang = "en"; cfg.team = "";

const server = { existing: new Set(["concept:old"]), previewStatus: 200, docExists: false,
  ties: {}, tiesStatus: 200, tieWriteStatus: 200, tieLive: 0, tiePeak: 0, extract: null };
let calls = [];
const json = (body, status = 200) => Response.json(body, { status });
globalThis.fetch = async (url, opts = {}) => {
  const path = new URL(url).pathname;
  const method = opts.method || "GET";
  const body = opts.body ? JSON.parse(opts.body) : undefined;
  calls.push({ method, path, body, query: Object.fromEntries(new URL(url).searchParams) });
  if (path === "/suggest-ties") {
    server.tieLive++; server.tiePeak = Math.max(server.tiePeak, server.tieLive);
    await new Promise((r) => setTimeout(r, 12));
    server.tieLive--;
    if (server.tiesStatus !== 200) return json({ error: "x" }, server.tiesStatus);
    const at = new URL(url).searchParams.get("node");
    return json({ executed: true, node: at, suggestions: server.ties[at] || [] });
  }
  if (path === "/doc") return json({ executed: true, title: "Plain note", text: "# Plain note\nbody", verified: true });
  if (method === "GET") return json({});
  if (path === "/import/preview") {
    if (server.previewStatus !== 200) return json({ error: "x" }, server.previewStatus);
    const nodes = body.pack?.fragment?.nodes || body.fragment?.nodes || [];
    const edges = body.pack?.fragment?.edges || body.fragment?.edges || [];
    const fresh = nodes.filter((n) => !server.existing.has(n.id));
    const old = nodes.filter((n) => server.existing.has(n.id));
    const files = body.docs || [];
    const docNew = files.filter(() => !server.docExists);
    const docChanged = files.filter(() => server.docExists);
    return json({ executed: true, kind: "import_preview", target: body.owner,
      counts: { new: { nodes: fresh.length, edges: edges.length, documents: docNew.length },
                changed: { nodes: old.length, edges: 0, documents: docChanged.length },
                skipped: { nodes: 0, edges: 0, documents: 0 } },
      new: [...fresh.map((n) => ({ id: n.id, kind: n.type, title: n.title })),
            ...docNew.map((d) => ({ id: "", kind: "document", title: d.title }))],
      changed: [...old.map((n) => ({ id: n.id, kind: n.type, fields: ["title"],
                  role_fields: n.id === "concept:old" ? ["gates"] : [] })),
                ...docChanged.map((d) => ({ id: "dexisting", kind: "document", title: d.title, fields: ["text"] }))],
      skipped: [], truncated: false });
  }
  if (path === "/ingest/fragment" && body.import_mode === undefined && !body.nodes && server.tieWriteStatus !== 200)
    return json({ error: "x" }, server.tieWriteStatus);
  if (path === "/ingest/pack" || path === "/ingest/fragment") {
    const nodes = body.pack?.fragment?.nodes || body.nodes || [];
    const edges = body.pack?.fragment?.edges || body.edges || [];
    const fresh = nodes.filter((n) => !server.existing.has(n.id));
    const old = nodes.filter((n) => server.existing.has(n.id));
    const replace = body.import_mode === "replace";
    return json({ executed: true, merged: { nodes: { created: fresh.length, matched: old.length }, edges: { created: edges.length } },
      operation_id: body.operation_id,
      landed: { created_ids: fresh.map((n) => n.id), replaced_ids: replace ? old.map((n) => n.id) : [], skipped: replace ? 0 : old.length,
        nodes: { created: fresh.length, replaced: replace ? old.length : 0, skipped: replace ? 0 : old.length },
        edges: { created: edges.length, replaced: 0, skipped: 0 }, documents: { created: 0, replaced: 0, skipped: 0 } } });
  }
  if (path === "/doc/put") return json({ executed: true, doc_id: "dnew", created: true });
  if (path === "/doc/extract") {
    if (!server.extract) return json({ executed: true, candidates: [] });
    const candidates = server.extract.map(({ title, slug }) => ({ title, slug, source: "heading" }));
    if (body.apply !== true) return json({ executed: true, domain: "notes", candidates });
    return json({ executed: true, candidates, mentions: 3,
      applied: { created: server.extract.length, matched: 0, created_ids: server.extract.map((c) => `concept:${c.slug}`) } });
  }
  throw new Error(`unexpected fixture request ${method} ${path}`);
};

const writes = () => calls.filter((c) => c.method === "POST" && c.path !== "/import/preview"
  && !(c.path === "/doc/extract" && c.body.apply !== true));
const sheets = () => [...document.querySelectorAll(".sheet-scrim")];
async function until(check, what) {
  for (let n = 0; n < 200; n++) { if (check()) return; await new Promise((r) => setTimeout(r, 10)); }
  assert.ok(check(), `did not settle: ${what}`);
}
function closeAll() { for (const s of sheets()) s.remove(); }
const pack = (nodes, edges = [], extra = {}) => new File([JSON.stringify({ vinc_pack: 1, manifest: {},
  fragment: { nodes, edges }, ...extra })], "demo.vincpack");
const node = (id, title = id) => ({ id, type: "concept", title });
const btn = (id) => document.querySelector(`.sheet-foot #${id}`);

{
  calls = []; closeAll();
  await openImportFiles([pack([node("concept:new1"), node("concept:old", "Old changed")], [{ from: "concept:new1", to: "concept:old", type: "relates_to" }])]);
  await until(() => btn("sheet-add"), "ready");
  assert.ok(calls.some((c) => c.path === "/import/preview"));
  assert.ok(calls.filter((c) => c.method === "POST").every((c) => c.path === "/import/preview"), "file choice sends only the preview");
  assert.equal(writes().length, 0);
  const text = document.querySelector(".sheet-body").textContent;
  assert.match(text, /demo\.vincpack/); assert.match(text, /concept:old/); assert.match(text, /gates/);
  assert.match(text, /Role fields/); assert.match(text, /Saved on this device only/);
  assert.equal(btn("sheet-replace").disabled, true, "replace waits for the box");
  assert.equal(btn("sheet-add").disabled, false);
  btn("sheet-replace").click(); await new Promise((r) => setTimeout(r, 30));
  assert.equal(writes().length, 0, "a disabled replace writes nothing");
  btn("sheet-add").click();
  await until(() => document.querySelector("#imp-receipt"), "receipt");
  assert.equal(writes().length, 2, "one write per chunk: nodes, then edges");
  assert.ok(writes().every((c) => c.path === "/ingest/pack" && c.body.import_mode === "add_new"));
  const w = writes()[0];
  assert.match(w.body.operation_id, /^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  assert.equal(w.body.replace_ids, undefined);
  const receipt = document.querySelector(".sheet-body").textContent;
  assert.match(receipt, /2 new items added/); assert.match(receipt, /Import ID/); assert.match(receipt, /There is no undo/);
  assert.match(document.querySelector(".imp-id").textContent, /^[0-9a-f-]{36}$/);
}

{
  calls = []; closeAll();
  await openImportFiles([pack([node("concept:new1"), node("concept:old", "Old changed")])]);
  await until(() => btn("sheet-replace"), "ready");
  const box = document.querySelector("#imp-replace-ok");
  assert.match(box.parentElement.textContent, /Replace 1 existing item/);
  btn("sheet-replace").click(); await new Promise((r) => setTimeout(r, 30));
  assert.equal(writes().length, 0);
  box.checked = true; box.dispatchEvent(new Event("change", { bubbles: true }));
  assert.equal(btn("sheet-replace").disabled, false);
  btn("sheet-replace").click();
  await until(() => document.querySelector("#imp-receipt"), "replace receipt");
  assert.equal(writes().length, 1);
  assert.equal(writes()[0].body.import_mode, "replace");
  assert.deepEqual(writes()[0].body.replace_ids, ["concept:old"]);
  assert.match(document.querySelector(".sheet-body").textContent, /1 existing item replaced/);
}

{
  calls = []; closeAll();
  const big = (i) => node(`concept:big${i}`, "x".repeat(1_300_000));
  await openImportFiles([pack([big(1), big(2), big(3)], [{ from: "concept:big1", to: "concept:big3", type: "relates_to" }])]);
  await until(() => btn("sheet-add"), "multi chunk ready");
  const previews = calls.filter((c) => c.path === "/import/preview");
  assert.ok(previews.length >= 3, "nodes then edges are previewed in chunks");
  const edgeChunk = previews.find((c) => c.body.pack.fragment.edges.length);
  assert.deepEqual([...edgeChunk.body.declared_ids].sort(), ["concept:big1", "concept:big3"], "edge chunks carry declared ids");
  assert.equal(writes().length, 0);
  btn("sheet-add").click();
  await until(() => document.querySelector("#imp-receipt"), "multi chunk receipt");
  const ids = writes().map((c) => c.body.operation_id);
  assert.ok(ids.length >= 3); assert.equal(new Set(ids).size, ids.length, "one distinct operation id per chunk");
}

for (const [status, state] of [[403, "readonly"], [404, "unsupported"]]) {
  calls = []; closeAll(); server.previewStatus = status;
  await openImportFiles([pack([node("concept:new1")])]);
  await until(() => document.querySelector(`[data-state="${state}"]`), state);
  assert.equal(btn("sheet-add"), null, `${state} shows no apply`);
  assert.equal(btn("sheet-replace"), null);
  assert.equal(document.querySelector(".error-banner"), null, `${state} is not an error`);
  assert.equal(writes().length, 0);
  server.previewStatus = 200;
}
{
  calls = []; closeAll(); dataMode.set("account"); cfg.team = "team-view";
  teamsApi.list = async () => [{ id: "team-view", name: "Viewer Team", role: "viewer", status: "active" }];
  await openImportFiles([pack([node("concept:new1")])]);
  await until(() => document.querySelector('[data-state="readonly"]'), "read only team");
  assert.equal(calls.filter((c) => c.method === "POST").length, 0, "a read only space is never asked");
  assert.equal(btn("sheet-add"), null);
  cfg.team = ""; dataMode.set("local");
}
{
  calls = []; closeAll();
  const doc = new File(["# Plain note\nbody"], "note.md");
  await openImportFiles([doc]);
  await until(() => btn("sheet-add"), "doc ready");
  assert.ok(calls.filter((c) => c.method === "POST").every((c) => c.path === "/import/preview"));
  const entry = calls.find((c) => c.path === "/import/preview").body.docs[0];
  assert.equal(entry.origin, "note.md"); assert.equal(entry.title, "Plain note"); assert.match(entry.content_hash, /^[0-9a-f]{64}$/);
  btn("sheet-add").click();
  await until(() => document.querySelector("#imp-receipt"), "doc receipt");
  assert.equal(writes().length, 1); assert.equal(writes()[0].path, "/doc/put");
  assert.equal(writes()[0].body.create_only, true); assert.equal(writes()[0].body.id, undefined);
}
{
  calls = []; closeAll(); server.docExists = true;
  await openImportFiles([new File(["# Plain note\nbody"], "note.md")]);
  await until(() => btn("sheet-add"), "doc existing ready");
  assert.equal(btn("sheet-add").disabled, true, "an existing document is not added in the default mode");
  const box = document.querySelector("#imp-replace-ok"); box.checked = true; box.dispatchEvent(new Event("change", { bubbles: true }));
  btn("sheet-replace").click();
  await until(() => document.querySelector("#imp-receipt"), "doc replace receipt");
  assert.equal(writes()[0].body.id, "dexisting"); assert.equal(writes()[0].body.create_only, undefined);
  server.docExists = false;
}
{
  calls = []; closeAll();
  await openImportFiles([new File(["not json"], "broken.vincpack")]);
  assert.match(document.querySelector(".sheet-body").textContent, /didn't finish/);
  assert.equal(calls.length, 0);
}
{
  calls = []; closeAll(); cfg.lang = "ko";
  await openImportFiles([pack([node("concept:new1"), node("concept:old")])]);
  await until(() => btn("sheet-add"), "ko ready");
  assert.equal(btn("sheet-add").textContent.trim(), "새 것만 추가");
  assert.equal(btn("sheet-replace").textContent.trim(), "추가하고 기존 것은 바꾸기");
  const all = document.querySelector(".sheet").textContent;
  assert.doesNotMatch(all, /[–—]/); assert.match(all, /바뀌는 것/);
  cfg.lang = "en";
}
{
  calls = []; closeAll();
  const el = document.createElement("div"); document.body.appendChild(el);
  renderIntake(el, { withHeader: false, withNewDoc: false });
  const input = el.querySelector("#file-input");
  Object.defineProperty(input, "files", { value: [pack([node("concept:new1")])], configurable: true });
  input.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => btn("sheet-add"), "intake ready");
  assert.equal(writes().length, 0, "choosing a file in Import writes nothing");
  assert.ok(calls.filter((c) => c.method === "POST").every((c) => c.path === "/import/preview"));
  btn("sheet-add").click();
  await until(() => el.querySelector("#add-more"), "intake success");
  assert.equal(writes().length, 1);
}

const sug = (id, title = id, score = 1, reason = "same_domain", tags = []) =>
  ({ id, title, domain: "d", shared_tags: tags, score, reason });
const fragmentWrites = () => calls.filter((c) => c.method === "POST" && c.path === "/ingest/fragment");
const askedNodes = () => calls.filter((c) => c.path === "/suggest-ties").map((c) => c.query.node);
const tieRows = (root = document) => [...root.querySelectorAll(".tie-row")];
const fresh14 = () => Array.from({ length: 14 }, (_, i) => node(`concept:n${i}`, `New ${i}`));
const tieFixture = () => ({
  "concept:n0": [sug("concept:n1", "New 1", 5, "shared_tags", ["alpha"]), sug("concept:other", "Other", 4),
                 sug("concept:n2", "New 2", 3, "same_title"), sug("concept:n3", "New 3", 2)],
  "concept:n1": [sug("concept:n0", "New 0", 5, "shared_tags", ["alpha"]), sug("concept:far", "Far", 1, "shared_neighbors")],
  "concept:n13": [sug("concept:n0", "New 0")],
});
async function importFresh() {
  await openImportFiles([pack(fresh14())]);
  await until(() => btn("sheet-add"), "ties ready");
  btn("sheet-add").click();
  await until(() => document.querySelector("#imp-receipt"), "ties receipt");
}

{
  await until(() => server.tieLive === 0, "earlier suggestion calls settled");
  calls = []; closeAll(); server.tiePeak = 0; server.ties = tieFixture();
  await importFresh();
  await until(() => tieRows().length, "tie rows");
  const importWrites = writes().length;
  assert.equal(tieRows().length, 4, "top three per concept, A-B and B-A merged, the 13th and 14th concepts never asked");
  assert.deepEqual([...askedNodes()].sort(), Array.from({ length: 12 }, (_, i) => `concept:n${i}`).sort());
  assert.equal(server.tiePeak, 2, "two calls at a time");
  assert.equal(fragmentWrites().length, 0, "nothing is written before an accept");
  const text = document.querySelector(".imp-ties").textContent;
  assert.match(text, /New 0 · New 1/); assert.match(text, /Shared tags: alpha/); assert.match(text, /Similar titles/);
  assert.doesNotMatch(text, /embedding/i); assert.doesNotMatch(text, /[–—]/);
  document.querySelector('[data-tie="0"]').click();
  await until(() => fragmentWrites().length === 1 && tieRows()[0].dataset.state === "linked", "one tie accepted");
  const one = fragmentWrites()[0].body;
  assert.deepEqual(one.edges, [{ type: "relates_to", from: "concept:n0", to: "concept:n1" }]);
  assert.equal(one.nodes, undefined, "an edges only fragment"); assert.equal(one.import_mode, undefined);
  assert.equal(one.owner, cfg.owner);
  assert.match(document.querySelector("[data-tie-all]").textContent, /Link all 3/);
  document.querySelector("[data-tie-all]").click();
  await until(() => fragmentWrites().length === 2 && tieRows().every((r) => r.dataset.state === "linked"), "the rest accepted");
  assert.equal(fragmentWrites()[1].body.edges.length, 3, "accept all is one fragment");
  assert.deepEqual(fragmentWrites()[1].body.edges.map((e) => e.to), ["concept:other", "concept:n2", "concept:far"]);
  assert.equal(document.querySelector("[data-tie-all]"), null);
  assert.match(document.querySelector(".tie-msg").textContent, /3 links added/);
  assert.equal(writes().length, importWrites + 2, "the import wrote once per chunk, the ties wrote two fragments");
  assert.equal(document.querySelector(".imp-ties .error-banner"), null);
}
{
  calls = []; closeAll(); server.ties = tieFixture();
  await importFresh();
  await until(() => tieRows().length, "tie rows again");
  document.querySelector("[data-tie-all]").click();
  await until(() => fragmentWrites().length === 1 && tieRows().every((r) => r.dataset.state === "linked"), "accept all");
  assert.equal(fragmentWrites().length, 1, "accept all is one write, not one per pair");
  assert.equal(fragmentWrites()[0].body.edges.length, 4);
  assert.equal(new Set(fragmentWrites()[0].body.edges.map((e) => [e.from, e.to].sort().join())).size, 4, "no pair twice");
}
{
  calls = []; closeAll(); server.ties = tieFixture(); server.tieWriteStatus = 500;
  await importFresh();
  await until(() => tieRows().length, "tie rows for a failed write");
  document.querySelector('[data-tie="1"]').click();
  await until(() => document.querySelector(".tie-msg .error-banner"), "failed accept says so");
  assert.match(document.querySelector(".tie-msg").textContent, /Couldn't link/);
  assert.equal(tieRows()[1].dataset.state, "open");
  assert.equal(document.querySelector('[data-tie="1"]').disabled, false, "it can be tried again");
  server.tieWriteStatus = 200;
  document.querySelector('[data-tie="1"]').click();
  await until(() => tieRows()[1].dataset.state === "linked", "retry works");
}
{
  calls = []; closeAll(); server.ties = {};
  await openImportFiles([pack([node("concept:new1"), node("concept:new2")])]);
  await until(() => btn("sheet-add"), "none ready");
  btn("sheet-add").click();
  await until(() => document.querySelector('[data-ties="none"]'), "no suggestions is a quiet hint");
  assert.match(document.querySelector('[data-ties="none"]').textContent, /No link suggestions/);
  assert.equal(document.querySelector(".error-banner"), null);
  assert.equal(document.querySelector(".imp-ties"), null);
  assert.equal(fragmentWrites().length, 0);
}
{
  calls = []; closeAll(); server.ties = tieFixture(); server.tiesStatus = 500;
  await importFresh();
  await until(() => document.querySelector('[data-ties="unavailable"]'), "failed calls are a quiet hint");
  assert.equal(document.querySelector(".error-banner"), null, "a failed suggestion call is not an error");
  assert.equal(document.querySelector(".imp-ties"), null);
  assert.ok(document.querySelector("#imp-receipt"), "the receipt is untouched");
  server.tiesStatus = 200;
}
{
  calls = []; closeAll(); server.ties = tieFixture();
  await openImportFiles([pack([node("decision:d1"), node("record:r1"), node("concept:doc.mirror", "Mirror")])]);
  await until(() => btn("sheet-add"), "no concept ready");
  btn("sheet-add").click();
  await until(() => document.querySelector("#imp-receipt"), "no concept receipt");
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(askedNodes().length, 0, "only new concepts are asked about");
  assert.equal(document.querySelector("#sheet-ties-slot").innerHTML, "");
}
{
  calls = []; closeAll(); cfg.lang = "ko"; server.ties = tieFixture();
  await importFresh();
  await until(() => tieRows().length, "korean tie rows");
  const ko = document.querySelector(".imp-ties").textContent;
  assert.match(ko, /연결 후보/); assert.match(ko, /연결 버튼을 누르기 전에는/); assert.match(ko, /같은 태그: alpha/);
  assert.match(ko, /4개 모두 연결/);
  assert.doesNotMatch(ko, /[–—]/); assert.doesNotMatch(ko, /임베딩|embedding/i);
  cfg.lang = "en";
}
{
  calls = []; closeAll(); dataMode.set("account"); cfg.team = "team-view";
  teamsApi.list = async () => [{ id: "team-view", name: "Viewer Team", role: "viewer", status: "active" }];
  const slot = document.createElement("div"); document.body.appendChild(slot);
  server.ties = tieFixture();
  await mountTies(slot, { owner: cfg.owner, ids: ["concept:n0", "concept:n1"] });
  assert.equal(askedNodes().length, 0, "a read only space gathers nothing, since nothing there could be accepted");
  assert.equal(slot.innerHTML, "");
  slot.remove(); cfg.team = ""; dataMode.set("local");
}
{
  calls = []; closeAll(); server.extract = [{ title: "Alpha heading", slug: "alpha" }, { title: "Beta heading", slug: "beta" }];
  server.ties = { "concept:alpha": [sug("concept:beta", "Beta heading", 3, "same_domain"), sug("concept:old-note", "Old note", 2)] };
  await openImportFiles([new File(["# Plain note\nbody"], "note.md")]);
  await until(() => btn("sheet-add"), "extract ready");
  btn("sheet-add").click();
  await until(() => document.querySelector("#sheet-extract"), "extract offer");
  assert.equal(askedNodes().length, 0, "no concepts exist yet, so nothing is asked");
  document.querySelector("#sheet-extract").click();
  await until(() => tieRows().length, "ties for the extracted concepts");
  assert.deepEqual([...askedNodes()].sort(), ["concept:alpha", "concept:beta"]);
  assert.equal(tieRows().length, 2);
  assert.match(tieRows()[0].textContent, /Alpha heading · Beta heading/);
  assert.equal(fragmentWrites().length, 0);
  document.querySelector("[data-tie-all]").click();
  await until(() => fragmentWrites().length === 1, "extracted ties accepted");
  assert.deepEqual(fragmentWrites()[0].body.edges.map((e) => [e.from, e.to]),
    [["concept:alpha", "concept:beta"], ["concept:alpha", "concept:old-note"]]);
}
{
  calls = []; closeAll(); localStorage.clear();
  const el = document.createElement("div"); document.body.appendChild(el);
  renderIntake(el, { withHeader: false, withNewDoc: false });
  const input = el.querySelector("#file-input");
  Object.defineProperty(input, "files", { value: [new File(["# Plain note\nbody"], "note.md")], configurable: true });
  input.dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => btn("sheet-add"), "intake extract ready");
  btn("sheet-add").click();
  await until(() => el.querySelector('[data-ex="open"]'), "intake extract offer");
  assert.equal(askedNodes().length, 0);
  el.querySelector('[data-ex="open"]').click();
  await until(() => el.querySelector('[data-ex="apply"]'), "intake extract list");
  el.querySelector('[data-ex="apply"]').click();
  await until(() => tieRows(el).length, "intake ties after the extraction");
  assert.deepEqual([...askedNodes()].sort(), ["concept:alpha", "concept:beta"]);
  assert.match(tieRows(el)[0].textContent, /Alpha heading · Beta heading/);
  assert.equal(fragmentWrites().length, 0, "the extraction ties wait for a button too");
  server.extract = null;
}
dom.window.close();
console.log("PASS: no write before a button; add new only and replace modes; box gates replace; chunked preview with declared ids; per chunk operation ids; read only and old server states show no apply; documents; Korean; done screen link suggestions (cap, two at a time, top three, merged pairs, one fragment, quiet hints, read only, extraction paths).");
process.exit(0);
