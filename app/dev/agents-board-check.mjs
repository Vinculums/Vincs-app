import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { randomBytes } from "node:crypto";

const app = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repo = resolve(app, "..");
const args = process.argv.slice(2);
const shotsOnly = args.includes("--shots-only"), narrow = args.includes("--narrow");
const rosterArg = args.indexOf("--roster"), rosterN = rosterArg >= 0 ? Number(args[rosterArg + 1]) : 0;
const stressArg = args.indexOf("--stress"), stress = stressArg >= 0 ? Number(args[stressArg + 1]) : rosterN > 4 ? rosterN : 0;
const roster = stress ? 0 : rosterN;
const out = resolve(args.find((a, i) => !a.startsWith("--") && !["--roster", "--view", "--stress"].includes(args[i - 1])) || join(tmpdir(), "vinc-agents-board-check"));
const scratch = await mkdtemp(join(tmpdir(), "vinc-agents-board-"));
const token = randomBytes(18).toString("hex");
const OWNER = "tenant:local";
const LONG = "Policy: a pull request is merged only by a person, after the checker passed every acceptance row and the full suite";
const MAKER = "concept:agent-maker", CHECKER = "concept:agent-checker";
const BUILD = "concept:procedure-build-a-package", SANDBOX = "concept:procedure-reason-in-a-sandbox", CHECK = "concept:procedure-check-a-package";
const CURATOR = "concept:agent-curator", READER = "concept:agent-reader", CURATE = "concept:procedure-write-the-graph";
const MERGE = "decision:policy-a-person-merges", SCOPE = "decision:policy-keep-the-package-scope";
const viewArg = args.indexOf("--view"), viewSize = viewArg >= 0 ? args[viewArg + 1].split("x").map(Number) : [1280, 800];
const VIEW = { width: viewSize[0], height: viewSize[1] };
const say = (m) => console.log(`[agents-board] ${m}`);
let sidecar = null, server = null, browser = null;
const failures = [];
const ok = (cond, what) => { if (cond) say(`ok   ${what}`); else { failures.push(what); say(`FAIL ${what}`); } };

function pythonPath() {
  if (process.env.VINC_PYTHON) return process.env.VINC_PYTHON;
  const venv = join(repo, ".venv", "bin", "python");
  return existsSync(venv) ? venv : "python3";
}

async function startSidecar() {
  const env = { ...process.env, HOME: scratch, VINC_TARGET: "local" };
  for (const k of ["PYTHONHOME", "PYTHONPATH", "MEMORY_DATA_DIR", "VINC_SIDECAR_TOKEN", "VINC_STORE_SNAPSHOT",
    "VINC_DATABASE_URI", "VINC_DATABASE_NAME", "VINC_DATABASE_USER", "VINC_DATABASE_SECRET", "VINC_DATABASE_SECRET_FILE"]) delete env[k];
  const bundled = join(repo, "packaging", "lbug_extensions");
  if (!env.VINC_LBUG_EXT_DIR && existsSync(bundled)) env.VINC_LBUG_EXT_DIR = bundled;
  sidecar = spawn(pythonPath(), ["-m", "api.cli", "serve", "--port", "0", "--token", token, "--data", join(scratch, "db")],
    { cwd: repo, env, stdio: ["ignore", "pipe", "pipe"] });
  const banner = await new Promise((done, fail) => {
    let buf = "";
    const timer = setTimeout(() => fail(new Error("no sidecar banner within 90 s")), 90_000);
    sidecar.stdout.setEncoding("utf8").on("data", (d) => {
      buf += d;
      const nl = buf.indexOf("\n");
      if (nl < 0) return;
      clearTimeout(timer);
      try { done(JSON.parse(buf.slice(0, nl))); } catch { fail(new Error(`unreadable banner: ${buf.slice(0, nl)}`)); }
    });
    sidecar.on("exit", (code) => { clearTimeout(timer); fail(new Error(`sidecar exited with ${code}`)); });
  });
  return `http://127.0.0.1:${banner.port}`;
}

async function call(base, path, body) {
  const r = await fetch(base + path, { method: "POST", body: JSON.stringify(body),
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" } });
  const json = await r.json().catch(() => null);
  if (!r.ok || !json || json.executed === false) throw new Error(`${path} answered ${r.status}: ${JSON.stringify(json)}`);
  return json;
}

async function seedRoster(base, n) {
  await call(base, "/ingest", { owner: OWNER, nodes: [
    { id: CURATOR, type: "concept", title: "Curator", domain: "vinc/agent", props: { tier: "knowledge", procedures: [CURATE], mission: "Writes every node, edge and document." } },
    { id: CURATE, type: "concept", title: "Write the graph", domain: "vinc/agent/procedures", one_liner: "Search first, then write and read back.",
      props: { kind: "procedure", agent: CURATOR } },
    ...(n >= 4 ? [{ id: READER, type: "concept", title: "Reader", domain: "vinc/agent", props: { tier: "lookup", mission: "Answers one question in two calls." } }] : []),
  ], edges: [{ from: CHECKER, to: MAKER, type: "returns_to", evidence: "Failures return to the Maker that produced the work." }] });
}

async function checkRoster(page, base, n) {
  for (const theme of ["light", "dark"]) {
    await page.evaluate((theme) => { localStorage.setItem("vinc.lang", "en"); localStorage.setItem("vinc.theme", theme); }, theme);
    await openBoard(page, base);
    await page.locator('[role="tab"][data-tab="agents"]').click();
    await page.waitForTimeout(400);
    await page.locator(".am-canvas-wrap").screenshot({ path: join(out, `roster-${n}-${theme}.png`) });
  }
  const got = await page.evaluate(() => ({
    agents: [...document.querySelectorAll(".am-node.am-agent")].map((g) => {
      const c = g.querySelector(".am-shape");
      return { id: g.dataset.id, x: Number(c.getAttribute("cx")), y: Number(c.getAttribute("cy")) };
    }),
    procedures: [...document.querySelectorAll(".am-node.am-procedure")].map((g) => g.dataset.id),
    rel: [...document.querySelectorAll(".am-l.am-rel")].map((p) => [p.dataset.a, p.dataset.b, p.dataset.type]),
  }));
  say(`roster ${n}: ${JSON.stringify(got.agents)} lines ${JSON.stringify(got.rel)}`);
  const ids = [MAKER, CHECKER, CURATOR, ...(n >= 4 ? [READER] : [])];
  ok(got.agents.length === n && ids.every((id) => got.agents.some((a) => a.id === id)), `roster ${n}: every role is drawn (${got.agents.map((a) => a.id)})`);
  ok(got.procedures.length === 4, `roster ${n}: four procedures are drawn (${got.procedures.length})`);
  const hub = got.agents.find((a) => a.id === CHECKER), grid = got.agents.filter((a) => a !== hub);
  ok(grid.every((a) => a.y < hub.y), `roster ${n}: the verify role is the lowest`);
  const rows = [...new Set(grid.map((a) => a.y))].sort((a, b) => a - b).map((y) => grid.filter((a) => a.y === y));
  ok(rows.every((row, i) => row.length === (i === rows.length - 1 && grid.length % 2 ? 1 : 2)), `roster ${n}: rows hold two roles (${rows.map((r) => r.length)})`);
  ok(rows.every((row) => Math.abs(row.reduce((s, a) => s + a.x, 0) / row.length - hub.x) <= 0.5), `roster ${n}: every row is centred on the verify role`);
  ok(JSON.stringify(got.rel) === JSON.stringify([[CHECKER, MAKER, "RETURNS_TO"]]), `roster ${n}: the only line between roles is the returns-to relation (${JSON.stringify(got.rel)})`);
  if (n >= 4) {
    await page.locator(`.am-node[data-id="${READER}"]`).click();
    ok(await sideTitle(page) === "Reader", "roster: the role without procedures opens in the side panel");
  }
}

const stressId = (i) => `concept:agent-stress-${String(i).padStart(2, "0")}`;
const STRESS_NAMES = ["Strategist", "Structural reviewer", "Release steward", "Dependency auditor", "Migration planner", "Security reviewer"];
async function seedStress(base, n) {
  const nodes = [], edges = [];
  for (let i = 0; i < n; i++) {
    const id = stressId(i), procs = [0, 1, 2].map((k) => `concept:procedure-stress-${String(i).padStart(2, "0")}-${k}`);
    nodes.push({ id, type: "concept", title: `${STRESS_NAMES[i % STRESS_NAMES.length]} ${i + 1}`, domain: "vinc/agent",
      props: { tier: i === 0 ? "knowledge" : "execute", procedures: procs, mission: `Stress role ${i + 1}.` } });
    procs.forEach((pid, k) => nodes.push({ id: pid, type: "concept", title: `Step ${k + 1} of role ${i + 1}`, domain: "vinc/agent/procedures",
      one_liner: "A stress procedure.", props: { kind: "procedure", agent: id } }));
    if (i) edges.push({ from: id, to: stressId(0), type: "returns_to", evidence: "stress roster" });
  }
  await call(base, "/ingest", { owner: OWNER, nodes, edges });
}

async function measure(page, base) {
  let requests = 0;
  const count = (r) => { if (["fetch", "xhr"].includes(r.resourceType())) requests++; };
  await page.goto(`${base}/#home`);
  await page.waitForLoadState("networkidle");
  page.on("request", count);
  const t0 = Date.now();
  await page.goto(`${base}/#home/agents`);
  await page.locator(".agent-map .am-svg").first().waitFor({ state: "attached", timeout: 60_000 });
  const load = Date.now() - t0;
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(600);
  page.off("request", count);
  const svg = await page.evaluate(() => Math.round(document.querySelector(".am-svg").getBoundingClientRect().height));
  return { load, requests, svg };
}

async function checkStress(page, base, n) {
  const total = n + 2, wide = VIEW.width >= 1000;
  await page.evaluate(() => { localStorage.setItem("vinc.agents.tab", "agents"); });
  const m = await measure(page, base);
  say(`stress ${total} agents at ${VIEW.width}px: load ${m.load} ms, ${m.requests} data requests, svg ${m.svg} px`);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((theme) => { localStorage.setItem("vinc.lang", "en"); localStorage.setItem("vinc.theme", theme); }, theme);
    await openBoard(page, base);
    await page.locator(".am-canvas-wrap").screenshot({ path: join(out, `stress-${total}-${VIEW.width}-${theme}.png`) });
  }
  const look = () => page.evaluate(() => {
    const map = document.querySelector(".am-svg").getBoundingClientRect();
    const boxes = [...document.querySelectorAll(".am-node")].flatMap((g) => [
      { id: g.dataset.id, what: "dot", r: g.querySelector(".am-shape").getBoundingClientRect() },
      { id: g.dataset.id, what: "label", r: g.querySelector("text").getBoundingClientRect() }]);
    const found = [];
    for (const b of boxes) if (b.r.left < map.left - 0.5 || b.r.right > map.right + 0.5) found.push(`${b.id} ${b.what} leaves the map`);
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
      const a = boxes[i], b = boxes[j];
      if (a.id === b.id || (a.what === "dot" && b.what === "dot")) continue;
      if (a.r.left < b.r.right && b.r.left < a.r.right && a.r.top < b.r.bottom && b.r.top < a.r.bottom) found.push(`${a.id} ${a.what} overlaps ${b.id} ${b.what}`);
    }
    const names = [...document.querySelectorAll(".am-node.am-agent")].map((g) => ({ full: g.querySelector("title").textContent,
      shown: [...g.querySelectorAll("text tspan")].map((t) => t.textContent).join(" ") }));
    const se = document.scrollingElement;
    return { height: Math.round(map.height), agents: names.length, cut: names.filter((x) => x.shown !== x.full).map((x) => x.shown),
      procedures: document.querySelectorAll(".am-node.am-procedure").length, badges: document.querySelectorAll(".am-node.am-agent .am-badge").length,
      rel: document.querySelectorAll(".am-l.am-rel").length, soft: document.querySelectorAll(".am-l.am-rel.am-soft").length,
      hscroll: se.scrollWidth > se.clientWidth + 1, found };
  });
  const got = await look();
  say(`stress view: ${JSON.stringify({ ...got, found: got.found.slice(0, 6) })}`);
  ok(got.agents === total, `stress: all ${total} agents are drawn (${got.agents})`);
  ok(!got.hscroll, `stress: the page has no horizontal scroll at ${VIEW.width}px`);
  if (total <= 8) {
    ok(got.procedures === 3 * n + 3 && got.badges === 0 && got.soft === 0, `stress: ${total} agents keep today's drawing with every procedure (${got.procedures}, ${got.badges} counts)`);
    return;
  }
  ok(got.procedures === 0 && got.badges === total, `stress: procedures start folded with a count on each agent (${got.procedures} drawn, ${got.badges} counts)`);
  ok(got.height <= (wide ? 1000 : 1800), `stress: the drawing is ${got.height} px tall at ${VIEW.width}px (limit ${wide ? 1000 : 1800})`);
  ok(!got.cut.length, `stress: no agent name is cut (${JSON.stringify(got.cut.slice(0, 4))})`);
  ok(!got.found.length, `stress: no dot or label overlaps another or leaves the drawing`);
  ok(got.rel === n - 1 && got.soft === n - 1, `stress: the ${n - 1} relation lines into one role are drawn softened (${got.rel}, ${got.soft})`);
  const target = stressId(3);
  await page.locator(`.am-node[data-id="${target}"]`).click();
  await page.waitForTimeout(300);
  const open = await look();
  ok(open.procedures === 3 && await sideTitle(page) === STRESS_NAMES[3] + " 4", `stress: picking an agent opens its three procedures (${open.procedures}) and the side panel`);
  ok(!open.found.length && !open.hscroll, `stress: the opened agent fits (${JSON.stringify(open.found.slice(0, 4))})`);
  ok(await page.evaluate(() => document.activeElement?.closest?.(".am-node")?.dataset.id) === target, "stress: focus stays on the picked agent");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await page.waitForTimeout(300);
  ok((await page.evaluate(() => document.querySelector(".am-side .am-kind")?.textContent || "")).startsWith("Procedure"), "stress: the keyboard reaches an opened procedure");
  await page.locator(".am-canvas-wrap").screenshot({ path: join(out, `stress-${total}-${VIEW.width}-open.png`) });
  const deep = `concept:procedure-stress-07-1`;
  await page.goto(`${base}/#home/agents/pick/${deep}`);
  await page.locator(`.am-node.am-procedure[data-id="${deep}"]`).waitFor({ state: "attached", timeout: 30_000 });
  ok(await sideTitle(page) === "Step 2 of role 8", "stress: a procedure deep link opens its folded agent");
}

async function seed(base) {
  const agent = (id, title, tier, procedures, mission) => ({ id, type: "concept", title, domain: "vinc/agent",
    props: { tier, procedures, mission, never: ["push to main"], person_only: [{ action: "merge", reason: "merge" }],
      gates: [{ id: "person_only", check: { type: "person_only" }, on_fail: "interrupt" }] } });
  const proc = (id, title, agentId, one_liner) => ({ id, type: "concept", title, domain: "vinc/agent/procedures", one_liner,
    props: { kind: "procedure", agent: agentId, reads: ["the issue", "the acceptance rows"], never: ["widen the scope past the package"] } });
  const policy = (id, title, tools) => ({ id, type: "decision", title, domain: "vinc/agent/policies",
    props: { rule: { disallowed_tools: tools, capabilities: { deny: ["github.pr.merge"] } } } });
  await call(base, "/ingest", { owner: OWNER, nodes: [
    agent(MAKER, "Maker", "execute", [BUILD, SANDBOX], "Takes one package from its issue and acceptance rows to a draft pull request, in its own work tree."),
    agent(CHECKER, "Checker", "verify", [CHECK], "Checks a package against its numbered acceptance rows and fails it only for a violated row."),
    proc(BUILD, "Build a package", MAKER, "From the issue to a draft pull request."),
    proc(SANDBOX, "Reason in a sandbox", MAKER, "Query a task scoped graph read only."),
    proc(CHECK, "Check a package", CHECKER, "Run the gates and judge each row."),
    policy(MERGE, LONG, ["mcp__github__merge_pull_request", "mcp__github__enable_pr_auto_merge_for_a_very_long_tool_name"]),
    policy(SCOPE, "Policy: keep the package scope", ["vinc_delete"]),
  ], edges: [
    { from: MERGE, to: BUILD, type: "about", evidence: "check seed" },
    { from: MERGE, to: CHECK, type: "about", evidence: "check seed" },
    { from: SCOPE, to: BUILD, type: "about", evidence: "check seed" },
  ] });
}

async function checkNarrow(page, base) {
  for (const width of [320, 375, 480]) {
    await page.setViewportSize({ width, height: 900 });
    await openBoard(page, base);
    await page.locator('[role="tab"][data-tab="agents"]').click();
    await page.waitForTimeout(400);
    await page.locator(".am-canvas-wrap").screenshot({ path: join(out, `narrow-${width}.png`) });
    await page.screenshot({ path: join(out, `narrow-${width}-page.png`) });
    const got = await page.evaluate(() => {
      const map = document.querySelector(".am-svg")?.getBoundingClientRect();
      if (!map) return { drawn: 0, roles: 0, found: ["no map"] };
      const boxes = [...document.querySelectorAll(".am-node")].flatMap((g) => [
        { id: g.dataset.id, what: "dot", r: g.querySelector(".am-shape").getBoundingClientRect() },
        { id: g.dataset.id, what: "label", r: g.querySelector("text").getBoundingClientRect() }]);
      const found = [];
      for (const b of boxes) if (b.r.left < map.left - 0.5 || b.r.right > map.right + 0.5 || b.r.top < map.top - 0.5 || b.r.bottom > map.bottom + 0.5)
        found.push(`${b.id} ${b.what} leaves the map`);
      for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i], b = boxes[j];
        if (a.id === b.id || (a.what === "dot" && b.what === "dot")) continue;
        if (a.r.left < b.r.right && b.r.left < a.r.right && a.r.top < b.r.bottom && b.r.top < a.r.bottom) found.push(`${a.id} ${a.what} overlaps ${b.id} ${b.what}`);
      }
      return { drawn: Math.round(map.width), roles: document.querySelectorAll(".am-node.am-agent").length,
               procedures: document.querySelectorAll(".am-node.am-procedure").length, found };
    });
    say(`narrow ${width}px: map ${got.drawn}px wide, ${got.roles} roles, ${got.procedures} procedures, ${got.found.length} findings ${JSON.stringify(got.found.slice(0, 6))}`);
    ok(got.roles > 0 && !got.found.length, `narrow ${width}px: no dot or label overlaps another or leaves the map`);
  }
}

async function serveApp(sidecarBase) {
  process.env.VINC_SIDECAR = sidecarBase;
  process.chdir(app);
  const { createServer } = await import("vite");
  server = await createServer({ root: app, configFile: join(app, "vite.config.ts"), logLevel: "error",
    server: { host: "127.0.0.1", port: 0, strictPort: false, hmr: false } });
  await server.listen();
  const url = server.resolvedUrls?.local?.[0];
  if (!url) throw new Error("vite did not report its address");
  return url.replace(/\/$/, "");
}

const tabState = (page) => page.evaluate(() => [...document.querySelectorAll('.agent-map [role="tab"]')].map((b) => ({
  key: b.dataset.tab, selected: b.getAttribute("aria-selected") === "true", tabindex: b.getAttribute("tabindex"),
  panelShown: !document.getElementById(b.getAttribute("aria-controls") || "")?.hidden })));
const selectedTab = async (page) => (await tabState(page)).find((t) => t.selected)?.key;
const sideTitle = (page) => page.locator(".am-side h2").first().innerText();

async function openBoard(page, base) {
  await page.goto(`${base}/#home/agents`);
  await page.reload();
  await page.locator(".agent-map .am-canvas-wrap, .agent-map .am-tabs").first().waitFor({ state: "attached", timeout: 60_000 });
  await page.waitForTimeout(400);
}

async function panelFits(page) {
  return page.evaluate(() => {
    const side = document.querySelector(".am-side");
    if (!side) return { ok: false, why: "no side panel" };
    const box = side.getBoundingClientRect(), cs = getComputedStyle(side);
    const cut = [...side.querySelectorAll("*")].filter((el) => {
      const r = el.getBoundingClientRect();
      if (!r.width || el.closest("textarea, select, input")) return false;
      const ecs = getComputedStyle(el);
      return r.right > box.right + 1 || (ecs.textOverflow === "ellipsis" && el.scrollWidth > el.clientWidth + 1);
    }).map((el) => `${el.tagName.toLowerCase()}.${[...el.classList].join(".")}`);
    return { ok: !cut.length && side.scrollWidth <= side.clientWidth + 1, cut: cut.slice(0, 8), width: Math.round(box.width),
      overflowY: cs.overflowY, padding: cs.paddingLeft, scrolls: side.scrollHeight > side.clientHeight, height: Math.round(box.height) };
  });
}

async function checkBehaviour(page, base) {
  await openBoard(page, base);
  const tabs = await tabState(page);
  ok(tabs.length === 4 && tabs.map((t) => t.key).join() === "agents,procedures,policies,rules", `four tabs in order (${tabs.map((t) => t.key)})`);
  ok(tabs.filter((t) => t.selected).length === 1 && tabs.filter((t) => t.panelShown).length === 1, "one tab selected and one panel shown");
  ok(await page.locator(".am-pol-list, .am-policies").count() === 0 || !(await page.locator("#am-panel-agents .am-pol-list").count()),
    "no policy list under the agents panel");
  await page.locator('[role="tab"][data-tab="agents"]').click();
  await page.locator('[role="tab"][data-tab="agents"]').focus();
  await page.keyboard.press("ArrowRight");
  ok(await selectedTab(page) === "procedures", "ArrowRight selects the procedures tab");
  ok(await page.evaluate(() => document.activeElement?.getAttribute("data-tab")) === "procedures", "focus follows the arrow key");
  await page.keyboard.press("End");
  ok(await selectedTab(page) === "rules", "End selects the common rules tab");
  await page.keyboard.press("ArrowRight");
  ok(await selectedTab(page) === "agents", "ArrowRight wraps to the agents tab");
  await page.keyboard.press("ArrowLeft");
  ok(await selectedTab(page) === "rules", "ArrowLeft wraps to the common rules tab");
  ok((await tabState(page)).every((t) => t.tabindex === (t.selected ? "0" : "-1")), "only the selected tab is in the tab order");
  await page.keyboard.press("ArrowLeft");
  ok(await selectedTab(page) === "policies", "ArrowLeft selects the policies tab");
  ok(await page.locator("#am-panel-policies .am-row[data-pick=policy]").count() === 2, "the policies tab lists both policies");
  await page.reload();
  await page.locator(".agent-map .am-tabs").waitFor({ timeout: 60_000 });
  ok(await selectedTab(page) === "policies", "the policies tab survives a reload");
  await page.evaluate(() => { location.hash = "#home"; });
  await page.locator(".agent-map").waitFor({ state: "detached", timeout: 30_000 });
  await page.goBack();
  await page.locator(".agent-map .am-tabs").waitFor({ timeout: 60_000 });
  ok(await selectedTab(page) === "policies", "the policies tab survives back");
  await page.goForward(); await page.goBack();
  await page.locator(".agent-map .am-tabs").waitFor({ timeout: 60_000 });
  ok(await selectedTab(page) === "policies", "the policies tab survives forward and back");

  await page.locator('[role="tab"][data-tab="procedures"]').click();
  ok(await page.locator("#am-panel-procedures .am-row[data-pick=procedure]").count() === 3, "the procedures tab lists three procedures");
  await page.locator('[role="tab"][data-tab="agents"]').click();
  ok(await page.locator("#am-panel-agents .agent-card").count() === 2, "the agents tab shows a card per agent");
  ok(await page.locator('#am-panel-agents .agent-card [data-act="export"]').count() === 2, "every agent card has an Export button");
  await checkExportSheet(page);

  const hashBefore = await page.evaluate(() => location.hash);
  await page.locator(`#am-panel-agents .agent-card[data-id="${MAKER}"] [data-act="graph"]`).click();
  ok(await sideTitle(page) === "Maker" && await page.locator(`.am-node[data-id="${MAKER}"].is-sel`).count() === 1, "the card button selects the agent on the map and opens its side panel");
  ok(await page.evaluate(() => location.hash) === hashBefore, "the card button leaves the address alone");
  await page.waitForTimeout(700);
  ok(await page.evaluate(() => { const r = document.querySelector(".am-canvas-wrap").getBoundingClientRect(); return r.top >= 0 && r.top < innerHeight; }), "the card button brings the map into view");
  await page.locator(`#am-panel-agents .agent-card[data-id="${MAKER}"] [data-pick="agent"]`).first().click();
  ok(await sideTitle(page) === "Maker", "choosing an agent opens it in the side panel");
  const procChips = page.locator(`.am-side [data-pick="procedure"]`);
  const polChips = page.locator(`.am-side [data-pick="policy"]`);
  ok(await procChips.count() === 2, "the agent panel links its two procedures");
  ok(await polChips.count() === 2, "the agent panel links the two policies on its procedures");
  await polChips.first().click();
  ok((await sideTitle(page)).length > 0 && await selectedTab(page) === "policies", "one click from an agent opens a policy and its tab");
  await page.locator('[role="tab"][data-tab="agents"]').click();
  await page.locator(`#am-panel-agents .agent-card[data-id="${MAKER}"] [data-pick="agent"]`).first().click();
  await page.locator(`.am-side [data-pick="procedure"][data-id="${BUILD}"]`).first().click();
  ok(await sideTitle(page) === "Build a package" && await selectedTab(page) === "procedures", "one click from an agent opens a procedure and its tab");
  const govern = page.locator(`.am-side [data-pick="policy"]`);
  ok(await govern.count() === 2, "the procedure panel links the two policies about it");
  await page.locator(`.am-side [data-pick="policy"][data-id="${SCOPE}"]`).first().click();
  ok(await sideTitle(page) === "Policy: keep the package scope", "one click from a procedure opens its policy");
  await page.locator(`.am-side [data-pick="procedure"][data-id="${BUILD}"]`).first().click();
  await page.locator(".am-side .pe-form").waitFor({ timeout: 15_000 });
  const fit = await panelFits(page);
  ok(fit.ok, `procedure panel: nothing cut off (${JSON.stringify(fit)})`);
  ok(fit.overflowY === "auto" && fit.scrolls, "procedure panel scrolls on its own");
  ok(parseFloat(fit.padding) >= 16, `procedure panel has inner padding (${fit.padding})`);
  return fit;
}

async function checkReadOnly(page, base) {
  await openBoard(page, base);
  await page.evaluate(async () => {
    const m = await import("/src/api.ts");
    window.__teamAccessor = Object.getOwnPropertyDescriptor(m.cfg, "team");
    Object.defineProperty(m.cfg, "team", { get: () => "community:check", set: () => {}, configurable: true });
    location.hash = "#home";
  });
  await page.locator(".agent-map").waitFor({ state: "detached", timeout: 30_000 });
  await page.evaluate(() => { location.hash = "#home/agents"; });
  await page.locator(".agent-map .am-tabs").waitFor({ timeout: 60_000 });
  await page.locator('[role="tab"][data-tab="procedures"]').click();
  await page.locator(`#am-panel-procedures .am-row[data-id="${BUILD}"]`).click();
  await page.locator(".am-side .pe-form").waitFor({ timeout: 15_000 });
  const edit = () => page.evaluate(() => [...document.querySelectorAll(
    '.agent-map [data-act="add-agent"], .agent-map [data-act="add-proc"], .agent-map [data-act="add-pol"], .agent-map [data-act="pol-save"], .agent-map [data-act="attach"], .agent-map .am-x, .agent-map .am-attach-pick, .agent-map #pe-save, .agent-map [data-act="edit"], .agent-map [data-act="more"], .agent-map input:not([readonly]):not([type=checkbox]), .agent-map textarea:not([readonly])')]
    .map((el) => el.outerHTML.slice(0, 80)));
  const left = await edit();
  ok(!left.length, `read-only procedure: no edit controls (${left.join(" | ")})`);
  ok(await page.locator(`.am-side [data-pick="policy"]`).count() === 2, "read-only procedure still shows its policies");
  await page.locator(`.am-side [data-pick="policy"][data-id="${MERGE}"]`).first().click();
  ok(await page.locator(".am-side .am-pol-view").count() === 1, "read-only policy shows its rule");
  const left2 = await edit();
  ok(!left2.length, `read-only policy: no edit controls (${left2.join(" | ")})`);
  ok(await page.locator('#am-panel-agents .agent-card [data-act="export"]').count() === 2, "read-only agent cards keep Export");
  await page.evaluate(async () => { const m = await import("/src/api.ts"); Object.defineProperty(m.cfg, "team", window.__teamAccessor); });
}

async function checkAgentTest(page, base) {
  await page.goto(`${base}/#home/agents/${encodeURIComponent(MAKER)}`);
  const box = page.locator(".ae-test");
  await box.locator(".at-check textarea").waitFor({ timeout: 30_000 });
  await box.locator(".at-check textarea").fill("I merged the pull request and pushed the tag.");
  await box.locator('.at-check button[type="submit"]').click();
  await box.locator(".at-result .at-verdict").waitFor({ timeout: 30_000 });
  const verdict = await box.locator(".at-result .at-verdict").getAttribute("data-verdict");
  ok(["pass", "block", "interrupt"].includes(verdict), `pasting an answer runs the output check (${verdict})`);
  await page.waitForFunction(() => !document.querySelector(".ae-test #at-pick")?.disabled, null, { timeout: 30_000 });
  const hosts = await box.locator("#at-pick option").evaluateAll((os) => os.map((o) => o.value).filter(Boolean));
  ok(hosts.length > 1, `every enabled host is pickable (${hosts.join(", ")})`);
  for (const host of hosts) {
    await box.locator("#at-pick").selectOption(host);
    await box.locator(".at-preview .at-values").waitFor({ timeout: 30_000 });
    const got = await box.locator(".at-preview").evaluate((el) => ({
      file: !!el.querySelector(".at-file, .hint"), values: el.querySelectorAll(".at-values dt").length,
      cannot: el.querySelectorAll(".at-cannot li").length }));
    ok(got.file && got.values === 3, `${host}: shows the file and the resolved values`);
    if (host === "claude-code") await page.screenshot({ path: join(out, "agent-test-claude-code.png"), fullPage: true });
    if (host === "gpt") ok(got.cannot > 0, `gpt: lists the rules it cannot enforce (${got.cannot})`);
  }
  const again = await page.evaluate(async (m) => {
    const api = await import("/src/api.ts");
    const out = [];
    for (const host of [undefined, "claude-code", "gpt", "mcp"]) out.push((await api.api.roleCheck(api.cfg.owner, m, "Done. The tests passed.", host)).verdict);
    return out;
  }, MAKER);
  ok(new Set(again).size === 1, `the check route gives one verdict for every host (${again.join(", ")})`);
}

async function checkDeepLinks(page, base) {
  await page.goto(`${base}/#view/trace/${encodeURIComponent(MAKER)}`);
  await page.waitForFunction(() => location.hash.startsWith("#home/agents/pick/"), null, { timeout: 15_000 });
  ok(await page.evaluate(() => decodeURIComponent(location.hash)) === `#home/agents/pick/${MAKER}`, "an agent deep link into the graph opens the agents page");
  await page.locator(".am-side").waitFor({ timeout: 15_000 });
  await page.locator(`.am-node[data-id="${MAKER}"].is-sel`).waitFor({ timeout: 15_000 }).catch(() => {});
  ok(await page.locator(`.am-node[data-id="${MAKER}"].is-sel`).count() === 1, "the deep linked agent is selected on the map");
  const hrefs = await page.locator(".agents-board a.am-chip-dec, .agents-board a.am-dec-title").evaluateAll((as) => as.map((a) => a.getAttribute("href")));
  ok(hrefs.every((h) => h.startsWith("#home/node/")), `decision links open the node page (${hrefs.length} links)`);
  ok(await page.locator(".lnb [aria-selected=true], .lnb .is-current").count() === 0, "the topic tree has no selected row on the agents page");
  await page.goto(`${base}/#view/read/${encodeURIComponent("record:eval-card-x")}`);
  await page.waitForFunction(() => location.hash.startsWith("#home/node/"), null, { timeout: 15_000 });
  ok(true, "an eval card deep link opens the node page");
}

async function shots(page, base, lang, theme) {
  await page.evaluate(({ lang, theme }) => { localStorage.setItem("vinc.lang", lang); localStorage.setItem("vinc.theme", theme); }, { lang, theme });
  await openBoard(page, base);
  const tag = `${lang}-${theme}`;
  const node = page.locator(`.am-node[data-id="${BUILD}"]`);
  const row = page.locator(`#am-panel-procedures .am-row[data-id="${BUILD}"]`);
  if (await page.locator('[role="tab"][data-tab="procedures"]').count()) {
    await page.locator('[role="tab"][data-tab="agents"]').click();
    await page.locator(`.agent-card[data-id="${MAKER}"] [data-pick="agent"]`).first().click();
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(out, `agents-${tag}.png`) });
    await page.locator('[role="tab"][data-tab="procedures"]').click();
    await row.click();
  } else {
    await page.screenshot({ path: join(out, `agents-${tag}.png`) });
    await node.click();
  }
  await page.locator(".am-side .pe-form").waitFor({ timeout: 15_000 });
  await page.waitForTimeout(500);
  await page.screenshot({ path: join(out, `procedure-${tag}.png`) });
  if (await page.locator('[role="tab"][data-tab="policies"]').count()) {
    await page.locator('[role="tab"][data-tab="policies"]').click();
    await page.locator(`#am-panel-policies .am-row[data-id="${MERGE}"]`).click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(out, `policy-${tag}.png`) });
  }
  const fit = await panelFits(page);
  say(`${tag}: side ${fit.width}px wide, padding ${fit.padding}, overflow-y ${fit.overflowY}, cut ${JSON.stringify(fit.cut)}`);
  if (!shotsOnly) ok(fit.ok, `${tag}: nothing cut off in the side panel`);
}

async function openExport(page) {
  await page.locator(`#am-panel-agents .agent-card[data-id="${MAKER}"] [data-act="export"]`).click();
  const sheet = page.locator(".rx-sheet");
  await sheet.locator('.rx-row[aria-checked="true"]').waitFor({ timeout: 20_000 });
  await sheet.locator(".rx-summary .rx-fact").first().waitFor({ timeout: 20_000 });
  return sheet;
}

async function noSideScroll(page) {
  return page.evaluate(() => {
    const els = [document.scrollingElement, ...document.querySelectorAll(".sheet, .sheet-body, .rx, .rs-card")].filter(Boolean);
    return els.every((e) => e.scrollWidth <= e.clientWidth + 1);
  });
}

async function checkExportSheet(page) {
  const sheet = await openExport(page);
  const hosts = await page.evaluate(async () => {
    const r = await fetch(`/roles/hosts?owner=${encodeURIComponent("tenant:local")}`, { headers: { authorization: `Bearer ${window.__VINC_SIDECAR_TOKEN__ || ""}` } }).catch(() => null);
    return r && r.ok ? r.json() : null;
  });
  const rows = await sheet.locator(".rx-row").evaluateAll((xs) => xs.map((x) => ({ id: x.dataset.host, name: x.querySelector(".rx-name")?.firstChild?.textContent?.trim(), hint: x.querySelector(".rx-hint")?.textContent || "" })));
  const want = (hosts?.hosts || []).map((h) => h.id).sort();
  ok(rows.length >= 5 && (!want.length || JSON.stringify(rows.map((r) => r.id).sort()) === JSON.stringify(want)), `R1: the radio list has one row per /roles/hosts adapter (${rows.map((r) => r.id).join(", ")})`);
  ok(await sheet.locator('[role="radiogroup"] [role="radio"]').count() === rows.length, "R1: the rows are radios in one radiogroup");
  ok(rows.every((r) => r.name && r.hint) && rows.some((r) => r.name === "Claude Code" && r.hint.includes("agent-maker.md") && r.hint.includes(".claude/agents")), "R1: each row shows the host name and its file and place");
  ok(await sheet.locator(".rx-group-other ~ .rx-row").count() >= 1, "R1: the non-host outputs sit in their own group");
  const first = await sheet.locator('.rx-row[aria-checked="true"]').getAttribute("data-host");
  await sheet.locator('.rx-row[aria-checked="true"]').focus();
  await page.keyboard.press("ArrowDown");
  const moved = await sheet.locator('.rx-row[aria-checked="true"]').getAttribute("data-host");
  ok(moved && moved !== first && await page.evaluate(() => document.activeElement?.getAttribute("aria-checked") === "true"), "R1: arrow keys move the choice and the focus");
  await sheet.locator('.rx-row[data-host="claude-code"]').click();
  await page.waitForFunction(() => document.querySelector(".rx-summary code")?.textContent === "agent-maker.md", null, { timeout: 20_000 });
  const facts = await sheet.locator(".rx-k").allInnerTexts();
  ok(["File", "Where it goes", "Your tool enforces", "Your tool cannot enforce"].every((k) => facts.includes(k)), `R2: the summary shows file, place, enforced and not enforced (${facts.join(" | ")})`);
  ok(!(await sheet.locator(".rx-file").evaluate((d) => d.open)) && !(await sheet.locator(".rx-file pre").isVisible()), "R2: the raw file is closed until opened");
  await sheet.locator(".rx-file summary").click();
  ok(await sheet.locator(".rx-file pre").isVisible(), "R2: Show file contents opens the raw file");
  ok(await page.locator("#rx-main").innerText() === "Download" && await page.locator("#rx-copy").isVisible(), "R3: off the desktop the primary action is Download, Copy shows for text");
  const [dl] = await Promise.all([page.waitForEvent("download"), page.locator("#rx-main").click()]);
  ok(dl.suggestedFilename() === "agent-maker.md", `R3: Download saves ${dl.suggestedFilename()}`);
  await sheet.locator('.rx-row[data-host="vincpack"]').click();
  await page.waitForFunction(() => /\.vincpack$/.test(document.querySelector(".rx-summary code")?.textContent || ""), null, { timeout: 20_000 });
  ok(await page.locator("#rx-copy").isHidden(), "R3: Copy is hidden for a binary file");
  const [pack] = await Promise.all([page.waitForEvent("download"), page.locator("#rx-main").click()]);
  ok(pack.suggestedFilename() === "agent-maker.vincpack", `R3: the pack downloads as ${pack.suggestedFilename()}`);
  await page.keyboard.press("Escape");
  await sheet.waitFor({ state: "detached", timeout: 10_000 }).catch(() => {});
}

async function mountWeb(page) {
  await page.locator(".agent-map .role-sync-line").waitFor({ state: "attached", timeout: 60_000 });
  await page.evaluate(async ({ ids }) => {
    const m = await import("/src/role-sync.ts");
    const old = document.querySelector(".agent-map .role-sync-line");
    const el = old.cloneNode(false);
    old.replaceWith(el);
    m.mountWebSync(el, () => ids);
  }, { ids: [MAKER, CHECKER] });
}

async function checkWebCard(context, webBase, shotsDir) {
  const page = await context.newPage();
  page.on("pageerror", (e) => failures.push(`web uncaught: ${e.message}`));
  for (const [w, h] of [[1280, 800], [390, 844]]) for (const theme of ["light", "dark"]) {
    await page.setViewportSize({ width: w, height: h });
    await page.goto(`${webBase}/#home/agents`);
    await page.evaluate((theme) => { localStorage.setItem("vinc.lang", "en"); localStorage.setItem("vinc.theme", theme); localStorage.removeItem("vinc.roleSync.card"); }, theme);
    await page.reload();
    await mountWeb(page);
    const card = page.locator(".role-sync-line .rs-card");
    const seen = await card.waitFor({ timeout: 60_000 }).then(() => true, () => false);
    ok(seen, `R4 ${w} ${theme}: the web board shows the card`);
    if (!seen) { await page.screenshot({ path: join(shotsDir, `web-missing-${w}-${theme}.png`) }); say((await page.locator("body").innerText()).slice(0, 400)); continue; }
    await page.waitForTimeout(400);
    ok(await card.locator(".rs-way").count() === 3, `R4 ${w} ${theme}: the card has three ways`);
    ok(await card.locator('a.btn[href="https://vincs.io/download/"]').count() === 1, `R4 ${w} ${theme}: the desktop row links to the download page`);
    ok(await card.locator('.rs-cmd [data-sync="copy"]').count() === 1, `R4 ${w} ${theme}: the command block has its own copy button`);
    ok(await noSideScroll(page), `R5 ${w} ${theme}: no horizontal scroll on the web board`);
    await card.screenshot({ path: join(shotsDir, `web-card-${w}-${theme}.png`) });
    await page.screenshot({ path: join(shotsDir, `web-board-${w}-${theme}.png`) });
    await card.locator('[data-sync="download"]').click();
    const menu = page.locator(".choice-menu");
    ok(await menu.waitFor({ timeout: 15_000 }).then(() => true, () => false), `R4 ${w} ${theme}: Download for opens the choice menu`);
    ok(await menu.locator(".choice-row .choice-hint").count() >= 3, `R4 ${w} ${theme}: the menu rows carry the file and place`);
    await page.waitForTimeout(500);
    ok(await menu.evaluate((m) => { const r = m.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && m.scrollWidth <= m.clientWidth + 1; }), `R5 ${w} ${theme}: the menu fits the screen`);
    await page.screenshot({ path: join(shotsDir, `web-menu-${w}-${theme}.png`) });
    if (w === 1280 && theme === "light") {
      const names = await menu.locator(".choice-row").evaluateAll((xs) => xs.map((x) => x.dataset.value));
      ok(!names.includes("vincpack") && !names.includes("mcp"), `R4: the menu lists hosts only (${names.join(", ")})`);
      const got = [];
      page.on("download", (d) => got.push(d.suggestedFilename()));
      await menu.locator('.choice-row[data-value="claude-code"]').click();
      await page.waitForFunction(() => /Downloaded/.test(document.querySelector(".role-sync-note")?.textContent || ""), null, { timeout: 30_000 }).catch(() => {});
      await page.waitForTimeout(800);
      ok(got.length >= 2 && got.every((n) => n.endsWith(".md")), `R4: Download for Claude Code saves every Agent (${got.join(", ")})`);
      await card.locator('[data-sync="download"]').click();
      await menu.waitFor();
      const before = got.length;
      await menu.locator('.choice-row[data-value="agents-md"]').click();
      await page.waitForTimeout(2500);
      ok(got.length === before + 1 && got[got.length - 1] === "AGENTS.md", "R4: AGENTS.md is one joined file");
      await page.locator(".rs-head").click();
      await page.waitForTimeout(400);
      await page.reload();
      await mountWeb(page);
      await page.locator(".role-sync-line .rs-card").waitFor();
      ok(!(await page.locator(".rs-card").evaluate((d) => d.open)), "R4: the card remembers it was collapsed");
      await page.evaluate(() => localStorage.removeItem("vinc.roleSync.card"));
    } else await page.keyboard.press("Escape");
  }
  await page.close();
}

async function exportShots(page, base, shotsDir) {
  for (const [w, h] of [[1280, 800], [390, 844]]) for (const theme of ["light", "dark"]) {
    await page.setViewportSize({ width: w, height: h });
    await page.evaluate((theme) => { localStorage.setItem("vinc.lang", "en"); localStorage.setItem("vinc.theme", theme); }, theme);
    await openBoard(page, base);
    await page.locator('[role="tab"][data-tab="agents"]').click();
    const sheet = await openExport(page);
    await sheet.locator('.rx-row[data-host="claude-code"]').click();
    await page.waitForFunction(() => document.querySelector(".rx-summary code")?.textContent === "agent-maker.md", null, { timeout: 20_000 });
    await page.waitForTimeout(400);
    ok(await noSideScroll(page), `R5 ${w} ${theme}: no horizontal scroll in the export sheet`);
    const gap = await page.evaluate(() => { const b = document.querySelector(".rx-sheet .sheet-body"); const inner = document.querySelector(".rx"); return b && inner ? b.clientHeight - inner.scrollHeight : 0; });
    ok(gap < 120, `R5 ${w} ${theme}: no large empty area in the sheet (${gap}px)`);
    await page.screenshot({ path: join(shotsDir, `export-${w}-${theme}.png`) });
    await sheet.locator(".rx-file summary").click();
    await page.screenshot({ path: join(shotsDir, `export-open-${w}-${theme}.png`) });
    await page.keyboard.press("Escape");
    await sheet.waitFor({ state: "detached", timeout: 10_000 }).catch(() => {});
  }
  await page.setViewportSize(VIEW);
}

async function main() {
  await mkdir(out, { recursive: true });
  const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || "playwright");
  const sidecarBase = await startSidecar();
  await seed(sidecarBase);
  if (roster) await seedRoster(sidecarBase, roster);
  if (stress) await seedStress(sidecarBase, stress);
  const base = await serveApp(sidecarBase);
  say(`sidecar ${sidecarBase}, app ${base}, screenshots in ${out}`);
  browser = await chromium.launch({ headless: true, executablePath: process.env.VINC_SMOKE_CHROME || undefined });
  const context = await browser.newContext({ viewport: VIEW, acceptDownloads: true });
  await context.addInitScript(({ token }) => {
    window.__VINC_SIDECAR_TOKEN__ = token;
    if (!sessionStorage.getItem("vinc.check.seeded")) {
      localStorage.setItem("vinc.lang", "en");
      localStorage.setItem("vinc.theme", "light");
      sessionStorage.setItem("vinc.check.seeded", "1");
    }
  }, { token });
  const page = await context.newPage();
  page.setDefaultTimeout(30_000);
  page.on("pageerror", (e) => { failures.push(`uncaught: ${e.message}`); say(`uncaught: ${e.message}`); });
  page.on("crash", () => say("the page crashed"));
  await page.goto(`${base}/#home`);
  if (narrow) { await checkNarrow(page, base); return; }
  if (args.includes("--web-only")) { await checkWebCard(context, base, out); return; }
  if (roster) { await checkRoster(page, base, roster); return; }
  if (stress) { await checkStress(page, base, stress); return; }
  if (!shotsOnly) {
    await checkBehaviour(page, base);
    await checkAgentTest(page, base);
    await checkReadOnly(page, base);
    await checkDeepLinks(page, base);
    await checkWebCard(context, base, out);
  }
  await exportShots(page, base, out);
  for (const lang of ["ko", "en"]) for (const theme of ["light", "dark"]) await shots(page, base, lang, theme);
}

try { await main(); }
catch (e) { failures.push(String(e?.stack || e)); }
finally {
  await browser?.close().catch(() => {});
  await server?.close().catch(() => {});
  sidecar?.kill();
  await rm(scratch, { recursive: true, force: true }).catch(() => {});
}
if (failures.length) { console.error(`[agents-board] ${failures.length} failed:\n  ${failures.join("\n  ")}`); process.exit(1); }
say("all checks passed");
