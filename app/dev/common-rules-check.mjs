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
const out = resolve(args.find((a, i) => !a.startsWith("--") && args[i - 1] !== "--view") || join(tmpdir(), "vinc-common-rules-check"));
const scratch = await mkdtemp(join(tmpdir(), "vinc-common-rules-"));
const token = randomBytes(18).toString("hex");
const OWNER = "tenant:local";
const MAKER = "concept:agent-maker", CHECKER = "concept:agent-checker";
const viewArg = args.indexOf("--view"), viewSize = viewArg >= 0 ? args[viewArg + 1].split("x").map(Number) : [1280, 800];
const VIEW = { width: viewSize[0], height: viewSize[1] };
const say = (m) => console.log(`[common-rules] ${m}`);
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


async function seed(base) {
  const agent = (id, title) => ({ id, type: "concept", title, domain: "vinc/agent", props: { tier: "execute", mission: title + " works." } });
  const build = "concept:procedure-build-a-package";
  await call(base, "/ingest", { owner: OWNER, nodes: [{ ...agent(MAKER, "Maker"), props: { ...agent(MAKER, "Maker").props, procedures: [build] } }, agent(CHECKER, "Checker"),
    { id: build, type: "concept", title: "Build a package", domain: "vinc/agent/procedures", one_liner: "From the issue to a draft pull request.", props: { kind: "procedure", agent: MAKER } }], edges: [] });
}

async function openRules(page, base) {
  await page.goto(`${base}/#home/agents`);
  await page.reload();
  await page.locator('.agent-map [role="tab"][data-tab="rules"]').waitFor({ timeout: 60_000 });
  await page.locator('.agent-map [role="tab"][data-tab="rules"]').click();
  await page.locator(".am-rules .common-rules").waitFor();
}

const countOf = async (page, id) => Number(await page.locator(`.am-acard[data-id="${id}"] [data-common-rules]`).getAttribute("data-common-rules"));
const resolved = async (base, id) => (await (await fetch(`${base}/roles?owner=${encodeURIComponent(OWNER)}&role=${encodeURIComponent(id)}`,
  { headers: { Authorization: `Bearer ${token}` } })).json()).policies?.map((p) => p.id) || [];

async function check(page, base, sidecarBase) {
  await openRules(page, base);
  await page.locator('[data-cr="add"]').click();
  await page.locator('.cr-new [name="title"]').fill("No merge by agents");
  await page.locator('.cr-new [name="statement"]').fill("A person merges.");
  await page.locator('.cr-new [name="forbid"]').fill("merge");
  await page.locator('[data-cr="create"]').click();
  await page.locator('.cr-rule[data-rule="decision:policy-no-merge-by-agents"]').waitFor();
  ok(true, "R1: a rule is added");
  ok((await resolved(sidecarBase, MAKER)).includes("decision:policy-no-merge-by-agents"), "R2: a whole space rule resolves for the Maker");
  ok((await resolved(sidecarBase, CHECKER)).includes("decision:policy-no-merge-by-agents"), "R2: a whole space rule resolves for the Checker");
  const card = page.locator('.cr-rule[data-rule="decision:policy-no-merge-by-agents"]');
  await card.locator('[name="title"]').fill("No merge by the Maker");
  await card.locator('input[value="agents"]').check();
  await card.locator(`.cr-agents input[value="${MAKER}"]`).check();
  await card.locator('[data-cr="save"]').click();
  await page.locator(".cr-top-status", { hasText: "Saved." }).waitFor();
  const t = await page.locator('.cr-rule[data-rule="decision:policy-no-merge-by-agents"] [name="title"]').inputValue();
  ok(t === "No merge by the Maker", `R1: the rule is edited (${t})`);
  ok((await resolved(sidecarBase, MAKER)).includes("decision:policy-no-merge-by-agents"), "R2: a chosen agents rule resolves for the chosen Maker");
  ok(!(await resolved(sidecarBase, CHECKER)).includes("decision:policy-no-merge-by-agents"), "R2: a chosen agents rule does not resolve for the Checker");
  await openRules(page, base);
  await page.locator('[role="tab"][data-tab="agents"]').click();
  const m = await countOf(page, MAKER), c = await countOf(page, CHECKER);
  ok(m === 1 && c === 0, `R4: the agent cards show the count (${m}, ${c})`);
  await page.screenshot({ path: join(out, "agents-count.png") });
  await page.goto(`${base}/#home/agents/${encodeURIComponent(MAKER)}`);
  await page.locator(".ae-common[data-common-rules]:not([hidden])").waitFor({ timeout: 30_000 });
  ok(await page.locator(".ae-common[data-common-rules]:not([hidden])").getAttribute("data-common-rules") === "1", "R4: the Agent editor shows the count");
  await openRules(page, base);
  await page.screenshot({ path: join(out, "rules.png") });
  page.once("dialog", (d) => d.accept());
  await page.locator('.cr-rule[data-rule="decision:policy-no-merge-by-agents"] [data-cr="remove"]').click();
  await page.locator(".cr-top-status", { hasText: "Removed." }).waitFor();
  ok(await page.locator(".cr-rule").count() === 0, "R1: the rule is removed");
  ok(!(await resolved(sidecarBase, MAKER)).includes("decision:policy-no-merge-by-agents"), "R1: a removed rule no longer resolves");
}

async function main() {
  await mkdir(out, { recursive: true });
  const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || "playwright");
  const sidecarBase = await startSidecar();
  await seed(sidecarBase);
  const base = await serveApp(sidecarBase);
  say(`sidecar ${sidecarBase}, app ${base}, screenshots in ${out}`);
  browser = await chromium.launch({ headless: true, executablePath: process.env.VINC_SMOKE_CHROME || undefined });
  const context = await browser.newContext({ viewport: VIEW });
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
  page.on("pageerror", (e) => failures.push(`uncaught: ${e.message}`));
  await page.goto(`${base}/#home`);
  await check(page, base, sidecarBase);
}

try { await main(); }
catch (e) { failures.push(String(e?.stack || e)); }
finally {
  await browser?.close().catch(() => {});
  await server?.close().catch(() => {});
  sidecar?.kill();
  await rm(scratch, { recursive: true, force: true }).catch(() => {});
}
if (failures.length) { console.error(`[common-rules] ${failures.length} failed:\n  ${failures.join("\n  ")}`); process.exit(1); }
say("all checks passed");
