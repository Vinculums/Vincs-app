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
const rosterArg = args.indexOf("--roster"), roster = rosterArg >= 0 ? Number(args[rosterArg + 1]) : 0;
const out = resolve(args.find((a, i) => !a.startsWith("--") && args[i - 1] !== "--roster" && args[i - 1] !== "--view") || join(tmpdir(), "vinc-procedure-order-check"));
const scratch = await mkdtemp(join(tmpdir(), "vinc-procedure-order-"));
const token = randomBytes(18).toString("hex");
const OWNER = "tenant:local";
const LONG = "Policy: a pull request is merged only by a person, after the checker passed every acceptance row and the full suite";
const MAKER = "concept:agent-maker", CHECKER = "concept:agent-checker";
const BUILD = "concept:procedure-build-a-package", SANDBOX = "concept:procedure-reason-in-a-sandbox", CHECK = "concept:procedure-check-a-package";
const CURATOR = "concept:agent-curator", READER = "concept:agent-reader", CURATE = "concept:procedure-write-the-graph";
const MERGE = "decision:policy-a-person-merges", SCOPE = "decision:policy-keep-the-package-scope";
const viewArg = args.indexOf("--view"), viewSize = viewArg >= 0 ? args[viewArg + 1].split("x").map(Number) : [1280, 800];
const VIEW = { width: viewSize[0], height: viewSize[1] };
const say = (m) => console.log(`[procedure-order] ${m}`);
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

const A = "concept:procedure-alpha", B = "concept:procedure-beta", C = "concept:procedure-gamma";
async function seedOrder(base) {
  const proc = (id, title, agent) => ({ id, type: "concept", title, domain: "vinc/agent/procedures", props: { kind: "procedure", agent } });
  await call(base, "/ingest", { owner: OWNER, nodes: [
    { id: MAKER, type: "concept", title: "Maker", domain: "vinc/agent", props: { tier: "execute", mission: "Builds.", procedures: [A, B, C] } },
    { id: CHECKER, type: "concept", title: "Checker", domain: "vinc/agent", props: { tier: "verify", mission: "Checks.", procedures: [] } },
    proc(A, "Alpha", MAKER), proc(B, "Beta", MAKER), proc(C, "Gamma", MAKER),
  ], edges: [] });
}
const names = (page) => page.locator(".po-row .po-name").allInnerTexts();
async function openAgent(page, base, id) {
  await page.goto(`${base}/#home/agents/${encodeURIComponent(id)}`);
  await page.reload();
  await page.locator(".ae-proc-order .po").waitFor({ timeout: 60_000 });
  await page.waitForTimeout(800);
}
async function checkOrder(page, base) {
  await openAgent(page, base, MAKER);
  ok(JSON.stringify(await names(page)) === JSON.stringify(["Alpha", "Beta", "Gamma"]), "R1: the seeded order shows");
  await page.locator('.po-row[data-id="concept:procedure-gamma"]').dragTo(page.locator('.po-row[data-id="concept:procedure-alpha"]'));
  await page.locator(".po-status", { hasText: "Saved." }).waitFor({ timeout: 15_000 });
  const dragged = await names(page);
  ok(JSON.stringify(dragged) === JSON.stringify(["Gamma", "Alpha", "Beta"]), `R1: dragging Gamma onto Alpha puts it first (${dragged})`);
  await openAgent(page, base, MAKER);
  const reloaded = await names(page);
  ok(JSON.stringify(reloaded) === JSON.stringify(["Gamma", "Alpha", "Beta"]), `R1: the order survives reload (${reloaded})`);
  await page.screenshot({ path: join(out, "order.png") });
  const row = page.locator('.po-row[data-id="concept:procedure-beta"]');
  await row.locator(".po-to").selectOption(CHECKER);
  await row.locator('[data-po="move"]').click();
  await page.locator(".po-status", { hasText: "Saved." }).waitFor({ timeout: 15_000 });
  ok(!(await names(page)).includes("Beta"), "R2: Beta left the Maker");
  await openAgent(page, base, MAKER);
  ok(!(await names(page)).includes("Beta"), "R2: Beta stays gone from the Maker after reload");
  await openAgent(page, base, CHECKER);
  ok(JSON.stringify(await names(page)) === JSON.stringify(["Beta"]), "R2: Beta shows on the Checker");
  await openAgent(page, base, MAKER);
  await page.locator('.po-row[data-id="concept:procedure-alpha"] [data-po="delete"]').click();
  const dialog = page.locator('.sheet[role="alertdialog"]');
  await dialog.waitFor({ timeout: 10_000 });
  ok((await dialog.innerText()).includes("Alpha"), "R4: deleting asks for confirmation and names the procedure");
  await page.screenshot({ path: join(out, "delete-confirm.png") });
  await dialog.locator("button", { hasText: "Delete" }).click();
  await page.locator(".po-status", { hasText: "Saved." }).waitFor({ timeout: 15_000 });
  await page.waitForTimeout(800);
  await openAgent(page, base, MAKER);
  ok(JSON.stringify(await names(page)) === JSON.stringify(["Gamma"]), "R4: Alpha is gone after reload");
}
let sidecarBase = "";
async function main() {
  await mkdir(out, { recursive: true });
  const { chromium } = await import(process.env.PLAYWRIGHT_MODULE || "playwright");
  sidecarBase = await startSidecar();
  await seedOrder(sidecarBase);
  const base = await serveApp(sidecarBase);
  browser = await chromium.launch({ headless: true, executablePath: process.env.VINC_SMOKE_CHROME || undefined });
  const context = await browser.newContext({ viewport: VIEW });
  await context.addInitScript(({ token }) => {
    window.__VINC_SIDECAR_TOKEN__ = token;
    if (!sessionStorage.getItem("vinc.check.seeded")) {
      localStorage.setItem("vinc.lang", "en"); localStorage.setItem("vinc.theme", "light");
      sessionStorage.setItem("vinc.check.seeded", "1");
    }
  }, { token });
  const page = await context.newPage();
  page.setDefaultTimeout(30_000);
  page.on("pageerror", (e) => failures.push(`uncaught: ${e.message}`));
  await page.goto(`${base}/#home`);
  await checkOrder(page, base);
}
try { await main(); }
catch (e) { failures.push(String(e?.stack || e)); }
finally {
  await browser?.close().catch(() => {});
  await server?.close().catch(() => {});
  sidecar?.kill();
  await rm(scratch, { recursive: true, force: true }).catch(() => {});
}
if (failures.length) { console.error(`[procedure-order] ${failures.length} failed:\n  ${failures.join("\n  ")}`); process.exit(1); }
say("all checks passed");
