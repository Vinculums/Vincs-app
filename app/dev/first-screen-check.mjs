import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const app = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repo = resolve(app, "..");
const arg = (name, fallback) => {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 ? process.argv[i + 1] : fallback;
};
const OUT = resolve(arg("out", join(tmpdir(), "vinc-first-screen")));
const PY = arg("python", process.env.VINC_TEST_PYTHON || "python3");
const work = mkdtempSync(join(tmpdir(), "vinc-first-screen-"));
const HOME = join(work, "home"), DIST = join(work, "dist");
mkdirSync(HOME, { recursive: true });
mkdirSync(OUT, { recursive: true });
const TOKEN = "first-screen-check";
const log = (m) => console.log(`[first-screen] ${m}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const port = await new Promise((ok) => {
  const s = createServer();
  s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => ok(p)); });
});

const built = spawnSync("npx", ["vite", "build", "--outDir", DIST, "--emptyOutDir", "--logLevel", "error"], { cwd: app, stdio: "inherit" });
assert.equal(built.status, 0, "vite build failed");

const sidecar = spawn(PY, ["-m", "api.cli", "serve", "--port", String(port), "--token", TOKEN], {
  cwd: repo, stdio: ["ignore", "ignore", "pipe"],
  env: { ...process.env, HOME, USERPROFILE: HOME, MEMORY_DATA_DIR: "", VINC_LBUG_EXT_DIR: join(repo, "packaging", "lbug_extensions") },
});
let sidecarErr = "";
sidecar.stderr.on("data", (d) => { sidecarErr = (sidecarErr + d).slice(-4000); });
delete process.env.MEMORY_DATA_DIR;

const base = `http://127.0.0.1:${port}`;
for (let i = 0; i < 240; i++) {
  const ok = await fetch(`${base}/health?live=1`).then((r) => r.ok, () => false);
  if (ok) break;
  if (sidecar.exitCode !== null) throw new Error(`sidecar exited: ${sidecarErr}`);
  await sleep(250);
}
const configFile = join(HOME, ".vinc", "config.json");
const config = () => (existsSync(configFile) ? JSON.parse(readFileSync(configFile, "utf8")) : {});

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
  ".woff2": "font/woff2", ".png": "image/png", ".json": "application/json", ".wasm": "application/wasm" };
const SHELL = `(() => {
  const opened = [];
  window.__firstScreen = { opened };
  const answers = {
    sidecar_conn: { port: ${port}, token: ${JSON.stringify(TOKEN)} },
    sidecar_alive: true, sidecar_status: "running", secret_available: false,
  };
  window.__TAURI_INTERNALS__ = {
    metadata: { currentWindow: { label: "main" }, currentWebview: { windowLabel: "main", label: "main" } },
    transformCallback: () => 0,
    invoke: async (cmd, args) => {
      if (cmd === "plugin:shell|open") { opened.push(args.path); return null; }
      return cmd in answers ? answers[cmd] : null;
    },
  };
})();`;

const browser = await chromium.launch(arg("chromium") ? { executablePath: arg("chromium") } : {});
const results = [];
const step = async (name, fn) => {
  try { results.push({ name, ok: true, detail: await fn() }); log(`ok   ${name}`); }
  catch (e) { results.push({ name, ok: false, detail: e.message, trail: trail.slice(-40) }); log(`FAIL ${name}: ${e.message}`); }
  trail.length = 0;
};

const trail = [];
async function launch(ctx) {
  const page = await ctx.newPage();
  page.on("console", (m) => trail.push(`console.${m.type()}: ${m.text()}`.slice(0, 300)));
  page.on("pageerror", (e) => trail.push(`pageerror: ${e.message}`.slice(0, 300)));
  page.on("request", (r) => { if (!r.url().startsWith("http://tauri.localhost")) trail.push(`${r.method()} ${r.url()}`.slice(0, 200)); });
  await page.route("http://tauri.localhost/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const file = join(DIST, path === "/" ? "index.html" : decodeURIComponent(path));
    if (!file.startsWith(DIST) || !existsSync(file)) return route.fulfill({ status: 404, body: "" });
    return route.fulfill({ status: 200, contentType: TYPES[extname(file)] || "application/octet-stream", body: readFileSync(file) });
  });
  await page.route(`${base}/**`, async (route) => {
    const req = route.request();
    if (req.method() === "OPTIONS") return route.fulfill({ status: 204, headers: { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "GET, POST" } });
    try {
      const r = await fetch(req.url(), { method: req.method(), headers: req.headers(), body: req.postDataBuffer() ?? undefined });
      return route.fulfill({ status: r.status, headers: { ...Object.fromEntries(r.headers), "access-control-allow-origin": "*" }, body: Buffer.from(await r.arrayBuffer()) });
    } catch { return route.abort(); }
  });
  await page.goto("http://tauri.localhost/");
  return page;
}
const READY = () => { const s = document.getElementById("shell"); return !document.getElementById("signin-screen") && s && !s.inert && !!document.querySelector("#surface .home"); };

async function context(lang, theme, viewport = { width: 1280, height: 820 }) {
  const ctx = await browser.newContext({ viewport, colorScheme: theme });
  await ctx.addInitScript(() => {
    window.__sawFirst = false;
    const t = setInterval(() => { if (document.getElementById("signin-screen")) { window.__sawFirst = true; clearInterval(t); } }, 5);
  });
  await ctx.addInitScript(SHELL);
  await ctx.addInitScript(([l, t]) => {
    if (!localStorage.getItem("vinc.lang")) localStorage.setItem("vinc.lang", l);
    if (!localStorage.getItem("vinc.theme")) localStorage.setItem("vinc.theme", t);
  }, [lang, theme]);
  return ctx;
}

for (const [lang, theme, width, height] of [["en", "light", 1280, 820], ["en", "dark", 1280, 820], ["ko", "light", 1280, 820], ["ko", "dark", 1280, 820],
  ["en", "light", 960, 600], ["en", "dark", 960, 600], ["ko", "light", 960, 600], ["ko", "dark", 960, 600]]) {
  const ctx = await context(lang, theme, { width, height });
  const page = await launch(ctx);
  await step(`${lang}/${theme} ${width}x${height}: the first screen offers this device and sign in, both in view`, async () => {
    await page.waitForSelector("#signin-screen #fr-local", { timeout: 30_000 });
    const ids = await page.$$eval("#signin-screen button", (bs) => bs.map((b) => b.id));
    for (const id of ["fr-signin", "fr-google", "fr-local"]) assert.ok(ids.includes(id), `missing ${id} in ${ids}`);
    const text = await page.textContent("#signin-screen");
    assert.ok(!/[—–]/.test(text), "a dash on screen");
    for (const id of ["fr-signin", "fr-local"]) {
      const box = await page.locator(`#${id}`).boundingBox();
      assert.ok(box && box.y >= 0 && box.y + box.height <= height, `#${id} outside the ${width}x${height} viewport: ${JSON.stringify(box)}`);
    }
    await page.screenshot({ path: join(OUT, `first-screen-${lang}-${theme}-${width}x${height}.png`) });
    return ids.join(", ");
  });
  await ctx.close();
}

{
  const ctx = await context("en", "light");
  let page = await launch(ctx);
  await step("row 1: choosing this device writes the config and the window copy and opens with no account", async () => {
    await page.click("#fr-local");
    await page.waitForFunction(READY, null, { timeout: 60_000 });
    const conf = config();
    const seen = await page.evaluate(() => ({ ...localStorage }));
    assert.equal(conf.mode, "local", `config ${JSON.stringify(conf)} at ${configFile}; window ${JSON.stringify(seen)}`);
    assert.equal(conf.mode_chosen, true);
    const win = await page.evaluate(() => ({ mode: localStorage.getItem("vinc.mode"), linked: localStorage.getItem("vinc.sync.linked") }));
    assert.equal(win.mode, "local");
    assert.equal(win.linked, null);
    return `config ${JSON.stringify(conf)}, window ${JSON.stringify(win)}`;
  });
  await step("row 3: local mode shows the Sign in control in #tb-space", async () => {
    await page.waitForSelector("#tb-space #tb-signin", { timeout: 10_000 });
    const label = (await page.textContent("#tb-signin")).trim();
    await page.screenshot({ path: join(OUT, "chip-en-light.png") });
    return `label "${label}"`;
  });
  await page.close();
  await step("row 2: a later launch with the local choice opens straight into the app", async () => {
    page = await launch(ctx);
    const seen = await page.evaluate(() => new Promise((ok) => {
      let saw = false;
      const t = setInterval(() => { if (document.getElementById("signin-screen")) saw = true; }, 20);
      setTimeout(() => { clearInterval(t); ok(saw); }, 6000);
    }));
    assert.equal(seen, false, "the first screen appeared");
    await page.waitForFunction(READY, null, { timeout: 30_000 });
    return "no first screen in 6 s; documents home shown";
  });
  await step("row 3: signing in from the top control offers the move to account mode", async () => {
    await page.click("#tb-signin");
    await page.waitForFunction(() => window.__firstScreen.opened.length > 0, null, { timeout: 15_000 });
    const url = await page.evaluate(() => window.__firstScreen.opened.at(-1));
    const state = decodeURIComponent(/state=([^&]+)/.exec(url)[1]);
    const r = await fetch(`${base}/connect/callback`, { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ state, key: "vinc_sk_firstscreencheck", email: "qa@example.invalid" }) });
    assert.equal(r.status, 200, `callback ${r.status}`);
    await page.waitForSelector("#st-panel #st-go", { timeout: 30_000 });
    await page.waitForSelector("#st-panel #st-keep");
    const chip = await page.$("#tb-signin");
    assert.equal(chip, null, "the chip stayed after sign-in");
    await page.screenshot({ path: join(OUT, "chip-signed-in-offer-en-light.png") });
    assert.equal(config().mode, "local", "the mode changed before the person chose");
    return "Settings › Storage opened with the account choice: move this device's data or switch without moving";
  });
  await step("row 4: Disconnect in local mode does not bring back a forced sign-in", async () => {
    await page.click('[data-cat="account"]');
    await page.waitForSelector("#acct-disc", { timeout: 10_000 });
    await page.click("#acct-disc");
    await page.waitForSelector("#acct-connect", { timeout: 10_000 });
    await page.waitForSelector("#tb-space #tb-signin", { timeout: 10_000 });
    await page.reload();
    const seen = await page.evaluate(() => new Promise((ok) => {
      let saw = false;
      const t = setInterval(() => { if (document.getElementById("signin-screen")) saw = true; }, 20);
      setTimeout(() => { clearInterval(t); ok(saw); }, 6000);
    }));
    assert.equal(seen, false, "the first screen came back after Disconnect");
    await page.waitForFunction(READY, null, { timeout: 30_000 });
    return `config after Disconnect ${JSON.stringify(config())}; relaunch opened the app and the chip is back`;
  });
  await ctx.close();
}

for (const [lang, theme] of [["en", "dark"], ["ko", "light"], ["ko", "dark"]]) {
  const ctx = await context(lang, theme);
  const page = await launch(ctx);
  await step(`${lang}/${theme}: no window copy, config says this device: the first screen never appears and the top Sign in control shows`, async () => {
    await page.waitForFunction(READY, null, { timeout: 30_000 });
    assert.equal(await page.evaluate(() => window.__sawFirst), false, "the first screen was drawn before the sidecar config answered");
    await page.waitForSelector("#tb-space #tb-signin", { timeout: 10_000 });
    await page.screenshot({ path: join(OUT, `chip-${lang}-${theme}.png`) });
    return (await page.textContent("#tb-signin")).trim();
  });
  await ctx.close();
}

await browser.close();
sidecar.kill("SIGTERM");
await sleep(500);
if (results.every((r) => r.ok)) rmSync(work, { recursive: true, force: true });
else log(`kept ${work}`);
console.log(JSON.stringify(results, null, 2));
log(`screenshots in ${OUT}`);
process.exit(results.every((r) => r.ok) ? 0 : 1);
