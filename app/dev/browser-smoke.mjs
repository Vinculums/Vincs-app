import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { randomBytes } from "node:crypto";

const app = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repo = resolve(app, "..");
const started = Date.now();
const scratch = await mkdtemp(join(tmpdir(), "vinc-app-smoke-"));
const out = resolve(process.env.VINC_SMOKE_OUT || join(scratch, "output"));
const token = randomBytes(18).toString("hex");
const OWNER = "tenant:local";
const SEED = {
  title: "Smoke harbour notes",
  topic: "smoke/harbour",
  phrase: "The lighthouse keeper logs every tide in the harbour ledger.",
  table: { cell: "high water", after: "The ledger closes at dusk." },
  query: "lighthouse",
  node: { id: "concept:smoke-lighthouse", title: "Lighthouse" },
  yard: { topic: "smoke/yard", ship: "concept:smoke-shipyard", dock: "concept:smoke-dockside" },
  role: { id: "concept:agent-smoke-keeper", title: "Agent role: Lighthouse keeper", jobTitle: "Keeper" },
  procedure: { id: "concept:procedure-smoke-log-tides", title: "Log the tides", leaves: ["episode", "decision"] },
};
const STEP_MS = 30_000;
const say = (m) => console.log(`[smoke ${((Date.now() - started) / 1000).toFixed(1)}s] ${m}`);

let sidecar = null, server = null, browser = null, context = null;
const sidecarLog = [];

function pythonPath() {
  if (process.env.VINC_PYTHON) return process.env.VINC_PYTHON;
  for (const p of [join(repo, ".venv", "bin", "python"), join(repo, ".venv", "Scripts", "python.exe")])
    if (existsSync(p)) return p;
  return process.platform === "win32" ? "python" : "python3";
}

async function startSidecar() {
  const env = { ...process.env, HOME: scratch, USERPROFILE: scratch, VINC_TARGET: "local" };
  for (const k of ["PYTHONHOME", "PYTHONPATH", "MEMORY_DATA_DIR", "VINC_SIDECAR_TOKEN", "VINC_STORE_SNAPSHOT",
    "VINC_DURABLE_ACK", "VINC_DATABASE_URI", "VINC_DATABASE_NAME", "VINC_DATABASE_USER", "VINC_DATABASE_SECRET",
    "VINC_DATABASE_SECRET_FILE", "VINC_EMBED_ENCODE"]) delete env[k];
  const bundled = join(repo, "packaging", "lbug_extensions");
  if (!env.VINC_LBUG_EXT_DIR && process.platform === "linux" && existsSync(bundled)) env.VINC_LBUG_EXT_DIR = bundled;
  const py = pythonPath();
  sidecar = spawn(py, ["-m", "api.cli", "serve", "--port", "0", "--token", token, "--data", join(scratch, "db")],
    { cwd: repo, env, stdio: ["ignore", "pipe", "pipe"] });
  sidecar.stderr.setEncoding("utf8").on("data", (d) => sidecarLog.push(d));
  const banner = await new Promise((ok, fail) => {
    let buf = "";
    const timer = setTimeout(() => fail(new Error("no startup banner within 90 s")), 90_000);
    sidecar.stdout.setEncoding("utf8").on("data", (d) => {
      buf += d;
      const nl = buf.indexOf("\n");
      if (nl < 0) return;
      clearTimeout(timer);
      try { ok(JSON.parse(buf.slice(0, nl))); } catch (e) { fail(new Error(`unreadable banner: ${buf.slice(0, nl)}`)); }
    });
    sidecar.on("error", (e) => { clearTimeout(timer); fail(new Error(`cannot start ${py}: ${e.message}`)); });
    sidecar.on("exit", (code) => { clearTimeout(timer); fail(new Error(`sidecar exited with ${code}`)); });
  });
  return `http://127.0.0.1:${banner.port}`;
}

async function call(base, path, body) {
  const r = await fetch(base + path, {
    method: body ? "POST" : "GET",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const json = await r.json().catch(() => null);
  if (!r.ok || !json || json.executed === false) throw new Error(`${path} answered ${r.status}: ${JSON.stringify(json)}`);
  return json;
}

async function seed(base) {
  const doc = await call(base, "/doc/put", { owner: OWNER, title: SEED.title, topic: SEED.topic,
    text: `# ${SEED.title}\n\n${SEED.phrase}\n\n| Tide | Height |\n|---|---|\n| ${SEED.table.cell} | 4 m |\n\n${SEED.table.after}\n` });
  await call(base, "/ingest", { owner: OWNER,
    nodes: [
      { id: SEED.node.id, type: "concept", title: SEED.node.title, domain: SEED.topic },
      { id: "concept:smoke-tide", type: "concept", title: "Tide", domain: SEED.topic },
      { id: SEED.yard.ship, type: "concept", title: "Shipyard", domain: SEED.yard.topic },
      { id: SEED.yard.dock, type: "concept", title: "Dockside", domain: SEED.yard.topic },
      { id: SEED.role.id, type: "concept", title: SEED.role.title, domain: "vinc/agent",
        props: { team: "Design", team_role: "lead", job_title: SEED.role.jobTitle, tier: "execute", rung: "fast", procedures: [SEED.procedure.id] } },
      { id: SEED.procedure.id, type: "concept", title: SEED.procedure.title, domain: "vinc/agent/procedures",
        props: { kind: "procedure", agent: SEED.role.id, writes_graph: SEED.procedure.leaves } },
    ],
    edges: [{ from: "concept:smoke-lighthouse", to: "concept:smoke-tide", type: "RELATES_TO" },
      { from: "concept:smoke-lighthouse", to: SEED.yard.ship, type: "relates_to" },
      { from: SEED.yard.ship, to: SEED.yard.dock, type: "relates_to" }] });
  return doc.doc_id;
}

async function serveApp(sidecarBase) {
  process.env.VINC_SIDECAR = sidecarBase;
  process.chdir(app);
  const { build, preview } = await import("vite");
  const configFile = join(app, "vite.config.ts");
  let outDir = process.env.VINC_SMOKE_DIST && resolve(process.env.VINC_SMOKE_DIST);
  if (!outDir) {
    outDir = join(scratch, "dist");
    await build({ root: app, configFile, logLevel: "error", build: { outDir, emptyOutDir: true } });
  }
  server = await preview({ root: app, configFile, logLevel: "warn", build: { outDir },
    preview: { host: "127.0.0.1", port: 0, strictPort: false, open: false } });
  const url = server.resolvedUrls?.local?.[0];
  if (!url) throw new Error("vite preview did not report its address");
  return url.replace(/\/$/, "");
}

const problems = [];
let seen = 0;
const timings = [];

async function step(name, page, body) {
  const t0 = Date.now();
  try {
    await body();
    if (problems.length > seen) throw new Error(problems.slice(seen).join("\n  "));
  } catch (e) {
    await mkdir(out, { recursive: true });
    const shot = join(out, `${name.replace(/[^a-z0-9]+/gi, "-")}.png`);
    await page.screenshot({ path: shot, fullPage: true }).catch(() => {});
    await context?.tracing.stop({ path: join(out, "trace.zip") }).catch(() => {});
    context = null;
    const err = new Error(`smoke step "${name}" failed: ${e?.message || e}\n  screenshot: ${shot}\n  trace: ${join(out, "trace.zip")}`);
    err.reported = true;
    throw err;
  }
  seen = problems.length;
  timings.push([name, Date.now() - t0]);
  say(`ok  ${name} (${Date.now() - t0} ms)`);
}

async function main() {
  const { chromium } = await import("playwright");
  say("starting the sidecar on an empty store");
  const sidecarBase = await startSidecar();
  const docId = await seed(sidecarBase);
  say(`seeded document ${docId} at ${sidecarBase}`);
  const base = await serveApp(sidecarBase);
  say(`app served at ${base}`);

  browser = await chromium.launch({ headless: process.env.VINC_SMOKE_HEADED !== "1",
    args: ["--host-resolver-rules=MAP tauri.localhost 127.0.0.1"],
    ...(process.env.VINC_SMOKE_CHROME ? { executablePath: process.env.VINC_SMOKE_CHROME } : {}) });
  context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await context.tracing.start({ screenshots: true, snapshots: true });
  await context.addInitScript(({ token }) => {
    window.__VINC_SIDECAR_TOKEN__ = token;
    if (!localStorage.getItem("vinc.lang")) localStorage.setItem("vinc.lang", "en");
  }, { token });
  await context.route("**/*", (route) => {
    const u = new URL(route.request().url());
    if (["127.0.0.1", "localhost"].includes(u.hostname) || u.protocol === "data:" || u.protocol === "blob:")
      return route.continue();
    problems.push(`request outside loopback: ${u.href}`);
    return route.abort();
  });
  const page = await context.newPage();
  page.on("pageerror", (e) => problems.push(`uncaught: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console error: ${m.text()}`); });
  page.setDefaultTimeout(STEP_MS);

  await step("shell mounts", page, async () => {
    await page.goto(`${base}/#home`);
    await page.locator("#lnb").waitFor({ state: "visible" });
    await page.locator("#surface .home").first().waitFor();
    await page.locator("#tb-to-graph").waitFor({ state: "visible" });
  });

  const row = page.locator(".home-row", { hasText: SEED.title });
  await step("home lists the seeded document", page, async () => {
    await row.first().waitFor({ state: "visible" });
  });

  await step("document opens with its text", page, async () => {
    await row.first().click();
    await page.waitForFunction((id) => location.hash.startsWith(`#home/doc/${id}`), docId);
    await page.locator("#home-ed", { hasText: SEED.phrase }).waitFor({ state: "visible" });
  });

  const gnbGap = (sel) => page.evaluate((sel) => {
    const s = document.querySelector("#tb-search").getBoundingClientRect();
    const a = document.querySelector(sel).getBoundingClientRect();
    return { left: Math.abs(s.left - a.left), right: Math.abs(s.right - a.right) };
  }, sel);
  const gnbFits = async (sel) => {
    try {
      await page.waitForFunction((sel) => {
        const s = document.querySelector("#tb-search")?.getBoundingClientRect();
        const a = document.querySelector(sel)?.getBoundingClientRect();
        return s && a && Math.abs(s.left - a.left) <= 1 && Math.abs(s.right - a.right) <= 1;
      }, sel, { timeout: 3000 });
    } catch {
      const g = await gnbGap(sel);
      throw new Error(`search edges off ${sel} by ${g.left}, ${g.right}`);
    }
  };

  await step("the GNB search lines up with the document text column and the crumbs sit at the top of the body", page, async () => {
    await page.waitForFunction(() => document.getElementById("topbar")?.hasAttribute("data-fitted"));
    await gnbFits(".home-doc");
    await page.locator("#surface .page-top .home-crumbs").waitFor({ state: "visible" });
    if (await page.locator("#topbar .home-crumbs").count()) throw new Error("crumbs are still in the top bar");
  });

  await step("Ctrl K focuses the search and leaves a closed sidebar closed", page, async () => {
    const toggle = page.locator("#tb-shell-toggle");
    const state = () => page.evaluate(() => document.getElementById("shell").dataset.lnb);
    if (await state() !== "closed") await toggle.click();
    await page.waitForFunction(() => document.getElementById("shell").dataset.lnb === "closed");
    await page.evaluate(() => document.activeElement?.blur());
    await page.keyboard.press("Control+k");
    await page.waitForFunction(() => document.activeElement?.id === "tb-q");
    if (await state() !== "closed") throw new Error("Ctrl K opened the sidebar");
    await gnbFits(".home-doc");
    await page.keyboard.press("Escape");
    await toggle.click();
    await page.waitForFunction(() => document.getElementById("shell").dataset.lnb === "open");
  });

  await step("the search mode menu and the ask panel open and close inside the GNB", page, async () => {
    await page.locator("#tb-mode").click();
    const menu = page.locator("#topbar #tb-modemenu");
    await menu.waitFor({ state: "visible" });
    await page.keyboard.press("Escape");
    await menu.waitFor({ state: "hidden" });
    await page.locator("#tb-mode").click();
    await page.locator('#tb-modemenu [data-m="find"]').click();
    await menu.waitFor({ state: "hidden" });
    if (await page.locator("#topbar #tb-chat").count() !== 1) throw new Error("the ask panel is not in the GNB");
  });

  const docText = async () => {
    const r = await call(sidecarBase, `/doc?id=${encodeURIComponent(docId)}&owner=${encodeURIComponent(OWNER)}`);
    return String(r.text ?? r.doc?.text ?? "");
  };
  const selectAllInCell = async (host, from, to, before = []) => {
    const cell = page.locator(`${host} td[contenteditable]`, { hasText: from }).first();
    await cell.click();
    for (const key of before) await page.keyboard.press(key);
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.type(to);
    let text = "";
    for (const t0 = Date.now(); Date.now() - t0 < 15_000; await page.waitForTimeout(250)) {
      text = await docText();
      if (text.includes(`| ${to} | 4 m |`)) break;
    }
    for (const kept of [`# ${SEED.title}`, SEED.phrase, "| Tide | Height |", SEED.table.after])
      if (!text.includes(kept)) throw new Error(`select all in a cell lost "${kept}"; saved body:\n${text}`);
    if (!text.includes(`| ${to} | 4 m |`)) throw new Error(`the cell was not replaced; saved body:\n${text}`);
  };

  const saveInCell = async (host, from, to, format = []) => {
    const cell = page.locator(`${host} td[contenteditable]`, { hasText: from }).first();
    await cell.click();
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.type(to);
    for (const key of format) { await page.keyboard.press("ControlOrMeta+a"); await page.keyboard.press(key); }
    const want = format.includes("ControlOrMeta+b") ? `**${to}**` : to;
    await page.evaluate(() => {
      window.__smokeSaveKey = null;
      window.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === "s" || e.code === "KeyS"))
          window.__smokeSaveKey = { prevented: e.defaultPrevented,
            target: e.target instanceof Element ? e.target.outerHTML.slice(0, 80) : String(e.target) };
      });
    });
    const t0 = Date.now();
    const put = page.waitForRequest((q) => new URL(q.url()).pathname === "/doc/put", { timeout: 10_000 });
    await page.keyboard.press("ControlOrMeta+s");
    const req = await put;
    const lag = Date.now() - t0;
    if (lag > 1500) throw new Error(`Ctrl+S in a cell did not save; the first save came ${lag} ms later, from autosave`);
    const seenKey = await page.evaluate(() => window.__smokeSaveKey);
    if (seenKey?.prevented !== true)
      throw new Error(`Ctrl+S in a cell left the browser's default action in place: ${JSON.stringify(seenKey)}`);
    await req.response();
    const text = await docText();
    for (const kept of [`# ${SEED.title}`, SEED.phrase, "| Tide | Height |", SEED.table.after])
      if (!text.includes(kept)) throw new Error(`saving from a cell lost "${kept}"; saved body:\n${text}`);
    if (!text.includes(`| ${want} | 4 m |`)) throw new Error(`Ctrl+S did not save the cell; saved body:\n${text}`);
  };

  await step("select all in a table cell replaces only that cell on the documents home", page, async () => {
    await selectAllInCell("#home-ed", SEED.table.cell, "low water",
      ["ControlOrMeta+a", "Backspace", "ControlOrMeta+z", "ControlOrMeta+a", "Delete", "ControlOrMeta+z",
       "ControlOrMeta+a", "ControlOrMeta+x"]);
  });

  await step("select all outside a table still selects the whole document", page, async () => {
    await page.locator("#home-ed .cm-line", { hasText: SEED.table.after }).click();
    await page.keyboard.press("ControlOrMeta+a");
    const picked = await page.evaluate(() => getSelection()?.toString() ?? "");
    for (const want of [SEED.phrase, SEED.table.after])
      if (!picked.includes(want)) throw new Error(`select all picked only: ${JSON.stringify(picked)}`);
    await page.keyboard.press("ArrowRight");
  });

  await step("Ctrl+S and bold in a table cell save that cell on the documents home", page, async () => {
    await saveInCell("#home-ed", "low water", "neap water", ["ControlOrMeta+b"]);
  });

  await step("graph draws the dial", page, async () => {
    await page.locator("#tb-to-graph").click();
    await page.waitForFunction(() => /^#view(\/|$)/.test(location.hash));
    await page.locator("#cmp-g #cmp-nodes .node").first().waitFor({ state: "visible" });
  });

  await step("the graph tools work from the toolbar above the graph and the search lines up with it", page, async () => {
    const legend = page.locator('#surface .dial-bar .cmp-tbtn[data-pop="legend"]');
    await legend.waitFor({ state: "visible" });
    if (await page.locator("#topbar .cmp-tools").count()) throw new Error("graph tools are in the top bar");
    await legend.click();
    await page.waitForFunction(() => document.querySelector('.dial-bar [data-pop="legend"]')?.getAttribute("aria-expanded") === "true");
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => document.querySelector('.dial-bar [data-pop="legend"]')?.getAttribute("aria-expanded") === "false");
    await page.waitForFunction(() => document.getElementById("topbar")?.hasAttribute("data-fitted"));
    const left = await page.evaluate(() => Math.abs(document.querySelector("#tb-search").getBoundingClientRect().left - document.querySelector("#view-canvas .dial-bar-start").getBoundingClientRect().left));
    if (left > 1) throw new Error(`search left edge off the graph toolbar by ${left}`);
  });

  for (const [w, h] of [[1280, 720], [390, 844]]) await step(`the graph legend opens fully inside a ${w}x${h} window`, page, async () => {
    await page.setViewportSize({ width: w, height: h });
    const back = await page.evaluate(() => location.hash);
    await page.evaluate(() => { location.hash = "#view"; });
    await page.locator("#cmp-g #cmp-nodes .node").first().waitFor({ state: "visible" });
    await page.waitForFunction(() => { const l = document.querySelector("#lnb"); if (!l) return true;
      if (l.getAnimations().length) return false; if (getComputedStyle(l).visibility === "hidden") return true;
      const r = l.getBoundingClientRect(), t = document.querySelector(".dial-bar").getBoundingClientRect();
      return r.right <= t.left || r.left >= t.right || r.bottom <= t.top || r.top >= t.bottom; });
    const hit = await page.evaluate(() => [...document.querySelectorAll(".dial-bar button")].filter((b) => b.offsetParent).map((b) => {
      const r = b.getBoundingClientRect(); const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return { b: b.getAttribute("aria-label") || b.textContent.trim(), ok: !!t && b.contains(t) }; }));
    if (!hit.length || hit.some((x) => !x.ok)) throw new Error(`view buttons covered at ${w}x${h}: ${JSON.stringify(hit)}`);
    await mkdir(out, { recursive: true });
    await page.screenshot({ path: join(out, `view-tools-${w}x${h}.png`) });
    const legend = page.locator('.dial-bar [data-pop="legend"]');
    await legend.click();
    await page.waitForFunction(() => document.querySelector('.dial-bar [data-pop="legend"]')?.getAttribute("aria-expanded") === "true");
    const box = await page.evaluate(() => { const p = document.querySelector('body > .cmp-pop:not([hidden])'); const r = p?.getBoundingClientRect();
      return r && { top: r.top, bottom: r.bottom, left: r.left, right: r.right, height: r.height, vw: innerWidth, vh: innerHeight, sy: document.scrollingElement.scrollHeight - innerHeight }; });
    await page.keyboard.press("Escape");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate((x) => { location.hash = x; }, back);
    await page.locator("#cmp-g #cmp-nodes .node").first().waitFor({ state: "visible" });
    if (!box || !(box.height > 0) || box.top < 0 || box.left < 0 || box.bottom > box.vh + 0.5 || box.right > box.vw + 0.5)
      throw new Error(`legend outside the ${w}x${h} viewport: ${JSON.stringify(box)}`);
  });

  await step("the graph tools row and the status line never overlap", page, async () => {
    const back = await page.evaluate(() => location.hash);
    const overlaps = [];
    for (const lang of ["en", "ko"]) for (const theme of ["light", "dark"]) {
      await page.evaluate(([l, t]) => { localStorage.setItem("vinc.lang", l); localStorage.setItem("vinc.theme", t); location.hash = "#view"; }, [lang, theme]);
      for (const [w, h] of [[1100, 720], [1280, 800], [1440, 900], [390, 844]]) {
        await page.setViewportSize({ width: w, height: h });
        await page.reload();
        await page.locator("#cmp-g #cmp-nodes .node").first().waitFor({ state: "visible" });
        await page.locator(".dial-bar [data-hop]").waitFor({ state: "visible" });
        await page.waitForFunction(() => document.querySelectorAll("#view-metrics .a2-metric").length >= 3);
        await page.waitForFunction(() => { const l = document.querySelector("#lnb"); return !l || !l.getAnimations().length; });
        const bad = await page.evaluate(() => {
          const wide = ["142", "140/142 (99%)", "2", "2026-09-13"];
          document.querySelectorAll("#view-metrics .a2-metric .pl-num").forEach((b, i) => { b.textContent = wide[i] ?? b.textContent; });
          const seen = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== "hidden" ? r : null; };
          const tools = [...document.querySelectorAll(".dial-bar button, .dial-bar a, .dial-bar .chip")].map((e) => [e, seen(e)]).filter(([, r]) => r);
          const cells = [...document.querySelectorAll("#view-metrics .a2-metric")].map((e) => [e, seen(e)]).filter(([, r]) => r);
          const out = [];
          for (const [e, r] of tools) {
            if (r.left < 0 || r.right > innerWidth + 0.5 || r.top < 0 || r.bottom > innerHeight + 0.5) out.push(`${e.textContent.trim() || e.getAttribute("aria-label")} leaves the window`);
            for (const [m, q] of cells) if (r.left < q.right && q.left < r.right && r.top < q.bottom && q.top < r.bottom)
              out.push(`${e.textContent.trim() || e.getAttribute("aria-label")} covers ${m.textContent.trim()}`);
          }
          return out;
        });
        await mkdir(out, { recursive: true });
        await page.screenshot({ path: join(out, `view-status-${w}x${h}-${lang}-${theme}.png`) });
        for (const b of bad) overlaps.push(`${w}x${h} ${lang} ${theme}: ${b}`);
      }
    }
    await page.evaluate((x) => { localStorage.setItem("vinc.lang", "en"); localStorage.removeItem("vinc.theme"); location.hash = x; }, back);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.reload();
    await page.locator("#cmp-g #cmp-nodes .node").first().waitFor({ state: "visible" });
    if (overlaps.length) throw new Error(overlaps.join("\n  "));
  });

  await step("the dial card sits beside the graph and never covers it", page, async () => {
    const where = await page.evaluate(() => { const c = document.querySelector("#view-canvas .dial-body .dial-card"), g = document.querySelector("#view-canvas .dial-scroll");
      const a = c?.getBoundingClientRect(), b = g?.getBoundingClientRect();
      return { card: !!c, inLnb: !!document.querySelector("#lnb .dial-card"), over: !!a && !!b && a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom }; });
    if (!where.card || where.inLnb || where.over) throw new Error(`dial card placement ${JSON.stringify(where)}`);
  });

  await step("typing in the search box does not filter the canvas and Enter goes to the first result", page, async () => {
    const scene = () => page.evaluate(() => [...document.querySelectorAll("#cmp-g #cmp-nodes .node")]
      .map((n) => `${n.getAttribute("data-id")}|${n.getAttribute("class")}`).join(","));
    const before = await scene();
    const hashBefore = await page.evaluate(() => location.hash);
    const q = page.locator("#tb-q");
    await q.waitFor({ state: "visible" });
    await q.fill(SEED.query);
    await page.locator("#tb-results .tb-row").first().waitFor({ state: "visible" });
    await page.waitForTimeout(300);
    if (await scene() !== before) throw new Error("the canvas changed while typing in the search box");
    await q.press("Enter");
    await page.waitForFunction((h) => location.hash !== h, hashBefore);
    await page.locator("#view-detail:not([hidden])").waitFor({ state: "visible" });
    await q.fill("");
  });

  await step("in the graph view a node result focuses the node in place", page, async () => {
    if (!/^#view(\/|$)/.test(await page.evaluate(() => location.hash))) throw new Error("Enter left the graph view");
    const q = page.locator("#tb-q");
    await q.fill(SEED.query);
    const order = page.locator("#tb-results .tb-group").first();
    await order.waitFor({ state: "visible" });
    if (await order.getAttribute("data-group") !== "nodes") throw new Error("the graph view does not list nodes first");
    const row = page.locator(`#tb-results .tb-row[data-id="${SEED.node.id}"]`);
    await row.waitFor({ state: "visible" });
    await row.click();
    await page.waitForFunction((id) => /^#view\//.test(location.hash) && decodeURIComponent(location.hash).includes(id), SEED.node.id);
    await page.locator("#view-detail:not([hidden])", { hasText: SEED.node.title }).waitFor({ state: "visible" });
    await q.fill("");
  });

  await step("the search page shows grouped results with the time range and the query in the GNB", page, async () => {
    await page.evaluate((q) => { location.hash = `#search/${encodeURIComponent(q)}`; }, SEED.query);
    await page.locator("#search-body .search-groups [data-hit]").first().waitFor({ state: "visible" });
    await page.locator("#surface #search-scope").waitFor({ state: "visible" });
    if (await page.locator("#surface input").count()) throw new Error("the search page has an input of its own");
    const v = await page.locator("#tb-q").inputValue();
    if (v !== SEED.query) throw new Error(`the GNB input holds ${JSON.stringify(v)}`);
  });

  await step("in the document view a node result opens the node page and never the graph", page, async () => {
    await page.evaluate(() => { location.hash = "#home"; });
    await page.locator("#surface .home").first().waitFor();
    const q = page.locator("#tb-q");
    await q.fill("");
    await q.fill(SEED.query);
    const first = page.locator("#tb-results .tb-group").first();
    await first.waitFor({ state: "visible" });
    if (await first.getAttribute("data-group") !== "docs") throw new Error("the document view does not list documents first");
    const row = page.locator(`#tb-results .tb-row[data-id="${SEED.node.id}"]`);
    await row.waitFor({ state: "visible" });
    await row.click();
    await page.waitForFunction((id) => location.hash === `#home/node/${encodeURIComponent(id)}`, SEED.node.id);
    await page.locator(".node-page, #surface .home").first().waitFor({ state: "visible" });
    if (/^#view/.test(await page.evaluate(() => location.hash))) throw new Error("the node result went to the graph");
  });

  await step("an agent result opens that item on the agents page", page, async () => {
    const q = page.locator("#tb-q");
    await q.fill("");
    await q.fill("keeper");
    const row = page.locator(`#tb-results .tb-group[data-group="agents"] .tb-row[data-id="${SEED.role.id}"]`);
    await row.waitFor({ state: "visible" });
    await row.click();
    await page.waitForFunction((id) => location.hash === `#home/agents/pick/${encodeURIComponent(id)}`, SEED.role.id);
    await page.locator(".am-main").first().waitFor({ state: "visible" });
    await q.fill("");
  });

  await step("the map, its card and the list each open the one Agent editor, and the view choice survives a reload", page, async () => {
    const pickHash = `#home/agents/pick/${encodeURIComponent(SEED.role.id)}`;
    const editorHash = `#home/agents/${encodeURIComponent(SEED.role.id)}`;
    const editor = page.locator("#ae-mission");
    const shots = process.env.VINC_EDITOR_SHOTS ? resolve(process.env.VINC_EDITOR_SHOTS) : "";
    if (shots) await mkdir(shots, { recursive: true });
    for (const [w, h] of [[1440, 900], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      await page.evaluate((x) => { location.hash = x; }, pickHash);
      const open = page.locator(".am-side .am-open-editor");
      await open.waitFor({ state: "visible" });
      if (shots) await page.screenshot({ path: join(shots, `map-agent-picked-${w}x${h}.png`) });
      await open.click();
      await page.waitForFunction((x) => location.hash === x, editorHash);
      await editor.waitFor({ state: "visible" });
      if (shots) await page.screenshot({ path: join(shots, `editor-from-map-${w}x${h}.png`) });
      await page.evaluate(() => { location.hash = "#home/agents"; });
      const cardOpen = page.locator(`.am-acard[data-id="${SEED.role.id}"] [data-act="open"]`);
      await cardOpen.waitFor({ state: "visible" });
      await cardOpen.click();
      await page.waitForFunction((x) => location.hash === x, editorHash);
      await editor.waitFor({ state: "visible" });
      if (shots) await page.screenshot({ path: join(shots, `editor-from-card-${w}x${h}.png`) });
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() => { location.hash = "#home/agents"; });
    await page.locator(".am-main").first().waitFor({ state: "visible" });
    if (await page.locator(".agents-view, [data-view]").count()) throw new Error("the agents page still offers a view toggle");
    if (await page.locator(".agents-team").count()) throw new Error("the agents page still draws the list board");
    await page.reload();
    await page.locator(".am-main").first().waitFor({ state: "visible" });
  });

  await step("the map opens one three step create path that never asks for a host", page, async () => {
    const shots = process.env.VINC_CREATE_SHOTS ? resolve(process.env.VINC_CREATE_SHOTS) : "";
    if (shots) await mkdir(shots, { recursive: true });
    const noHost = async (where) => {
      const text = await page.locator(".agent-create").innerText();
      if (/host|호스트/i.test(text)) throw new Error(`${where} mentions a host: ${text}`);
    };
    const made = [];
    for (const [w, h] of [[1440, 900], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      await page.evaluate(() => { location.hash = "#home/agents"; });
      const add = page.locator('.agent-map [data-act="add-agent"]');
      await add.waitFor({ state: "visible" });
      await add.click();
      await page.waitForFunction(() => location.hash === "#home/agents/new");
      const name = page.locator("#ac-name");
      await name.waitFor({ state: "visible" });
      await noHost("step one");
      const title = `Smoke scribe ${w}`;
      await name.fill(title);
      await page.locator("#ac-mission").fill("Write the tide log for each shift.");
      if (shots) await page.screenshot({ path: join(shots, `step1-${w}x${h}.png`) });
      await page.locator("#ac-next").click();
      const tier = page.locator('.ac-tier [data-tier="knowledge"]');
      await tier.waitFor({ state: "visible" });
      await noHost("step two");
      await tier.click();
      await page.locator('.ac-tier [data-tier="knowledge"][aria-checked="true"]').waitFor({ state: "visible" });
      if (shots) await page.screenshot({ path: join(shots, `step2-${w}x${h}.png`) });
      await page.locator("#ac-next").click();
      const picked = page.locator('.ac-rung .chip[aria-checked="true"]');
      await picked.waitFor({ state: "visible" });
      await page.locator(".ac-effort").waitFor({ state: "visible" });
      await noHost("step three");
      const rung = await picked.getAttribute("data-rung");
      if (rung !== "fast") throw new Error(`step three preselected ${rung}, not the space default fast`);
      if (shots) await page.screenshot({ path: join(shots, `step3-${w}x${h}.png`) });
      await page.locator("#ac-next").click();
      const open = page.locator("#ac-open");
      await open.waitFor({ state: "visible" });
      await page.locator(".ac-host").waitFor({ state: "visible" });
      if (shots) await page.screenshot({ path: join(shots, `result-${w}x${h}.png`) });
      const href = await open.getAttribute("href");
      made.push(decodeURIComponent(href.split("/").pop()));
      await open.click();
      await page.locator("#ae-mission").waitFor({ state: "visible" });
      const mission = await page.locator("#ae-mission").inputValue();
      if (mission !== "Write the tide log for each shift.") throw new Error(`editor shows mission ${mission}`);
    }
    for (const id of made) {
      const r = await call(sidecarBase, `/roles?owner=${encodeURIComponent(OWNER)}&role=${encodeURIComponent(id)}`);
      const props = r?.node?.props || {};
      for (const k of ["mission", "tier", "rung", "never", "person_only"]) if (!(k in props)) throw new Error(`${id} lacks ${k}`);
      if (props.rung !== "fast" || props.tier !== "knowledge") throw new Error(`${id} stored ${props.tier}/${props.rung}`);
      const gates = (props.gates || []).map((g) => g.id).sort().join();
      if (gates !== "handoff_manifest,person_only,side_effect_evidence") throw new Error(`${id} gates ${gates}`);
      if ((r.warnings || []).length) throw new Error(`${id} has contract warnings ${JSON.stringify(r.warnings)}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() => { location.hash = "#home/agents"; });
    await page.locator(".am-main").first().waitFor({ state: "visible" });
  });

  const go = (hash) => page.evaluate((h) => { location.hash = h; }, hash);
  const card = page.locator(".dial-card");

  await step("node card opens its rail", page, async () => {
    await go(`#view/trace/${encodeURIComponent(SEED.node.id)}`);
    await card.locator(`[data-open="${SEED.node.id}"]`).waitFor({ state: "visible" });
    if (await page.locator(".float-card").count()) throw new Error("unexpected floating card over dial");
    await card.locator(`[data-open="${SEED.node.id}"]`).click();
    await page.locator("#view-detail:not([hidden])", { hasText: SEED.node.title }).waitFor({ state: "visible" });
  });

  if (process.env.VINC_SMOKE_SHOTS) await step("card screenshots", page, async () => {
    const dir = resolve(process.env.VINC_SMOKE_SHOTS);
    await mkdir(dir, { recursive: true });
    const boxes = () => page.evaluate(() => {
      const r = (sel) => { const e = document.querySelector(sel); if (!e || e.hidden) return null;
        const b = e.getBoundingClientRect(); return b.width && b.height ? [b.left, b.top, b.right, b.bottom] : null; };
      return { card: r(".dial-card"), detail: r("#view-detail:not([hidden])"),
        tools: [...document.querySelectorAll("#view-canvas button, #view-canvas .cmp-tools, #view-canvas [role=toolbar]")]
          .filter((e) => !e.closest(".dial-card")).map((e) => { const b = e.getBoundingClientRect();
            return b.width && b.height ? [b.left, b.top, b.right, b.bottom, e.id || e.className] : null; }).filter(Boolean) };
    });
    const hit = (a, b) => a && b && a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
    for (const [w, h] of [[1440, 900], [1100, 800]]) {
      await page.setViewportSize({ width: w, height: h });
      await page.waitForTimeout(400);
      const b = await boxes();
      const over = [hit(b.card, b.detail) && "detail", ...b.tools.filter((t) => hit(b.card, t)).map((t) => `control ${t[4]}`)].filter(Boolean);
      const name = `card-${w}x${h}-detail.png`;
      await page.screenshot({ path: join(dir, name) });
      say(`shot ${name} card=${JSON.stringify(b.card)} detail=${JSON.stringify(b.detail)} overlaps=${over.join(",") || "none"}`);
      if (over.length) throw new Error(`the card covers ${over.join(", ")} at ${w}x${h}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  await step("a topic page lists its node and opens the node page in the document view", page, async () => {
    await go(`#home/topic/${encodeURIComponent(SEED.topic)}`);
    const nodeRow = page.locator(".home-nodes .home-node-row", { hasText: SEED.node.title });
    await nodeRow.first().waitFor({ state: "visible" });
    await nodeRow.first().click();
    await page.waitForFunction((id) => location.hash === `#home/node/${encodeURIComponent(id)}`, SEED.node.id);
    await page.locator(".home-node-title", { hasText: SEED.node.title }).waitFor({ state: "visible" });
    await page.locator(".home-node-card .ha-node-title", { hasText: SEED.node.title }).waitFor({ state: "visible" });
  });

  await step("reader shows the document text", page, async () => {
    await go(`#view/doc/${encodeURIComponent(docId)}`);
    await page.locator("#view-detail #rdr-host .cm-editor").waitFor({ state: "visible" });
    await page.locator("#view-detail #rdr-host", { hasText: SEED.phrase }).waitFor({ state: "visible" });
  });

  await step("select all in a table cell replaces only that cell in the graph reader", page, async () => {
    await selectAllInCell("#view-detail #rdr-host", "neap water", "slack water");
  });

  await step("Ctrl+S in a table cell saves that cell in the graph reader", page, async () => {
    await saveInCell("#view-detail #rdr-host", "slack water", "still water");
  });

  await step("one location state: centre, address and title follow every click and Back walks them in place", page, async () => {
    const enc = encodeURIComponent;
    const read = () => page.evaluate(() => ({ hash: location.hash, title: document.title,
      centre: document.querySelector("#cmp-nodes .node.sel")?.getAttribute("data-id") || "",
      depth: history.state?.vinc ?? 0, mark: document.querySelector("#view-canvas")?.dataset.smoke || "" }));
    const expect = async (want, label) => {
      await page.waitForFunction(({ hash, title }) => location.hash === hash && document.title.includes(title), want, { timeout: 15_000 })
        .catch(async () => { throw new Error(`${label}: wanted ${JSON.stringify(want)}, got ${JSON.stringify(await read())}`); });
    };
    await go(`#view/${enc(SEED.topic)}`);
    await page.locator("#cmp-nodes .node").first().waitFor({ state: "visible" });
    await expect({ hash: `#view/${enc(SEED.topic)}`, title: "harbour", chip: "harbour" }, "topic opened");
    await page.evaluate(() => { document.querySelector("#view-canvas").dataset.smoke = "kept"; });
    const before = (await read()).depth;
    await page.locator(`#cmp-nodes .node[data-id="${SEED.node.id}"]`).first().click();
    await expect({ hash: `#view/${enc(SEED.topic)}/trace/${enc(SEED.node.id)}`, title: SEED.node.title, chip: SEED.node.title }, "node clicked");
    if ((await read()).depth !== before + 1) throw new Error("a focus change did not push one history entry");
    await page.waitForFunction((id) => document.querySelector("#cmp-nodes .node.sel")?.getAttribute("data-id") === id, SEED.node.id)
      .catch(() => { throw new Error("the clicked node is not the selected node on the canvas"); });
    await go(`#view/${enc(SEED.topic)}`);
    await expect({ hash: `#view/${enc(SEED.topic)}`, title: "harbour", chip: "harbour" }, "address to the topic");
    await go(`#view/${enc(SEED.topic)}/trace/${enc(SEED.node.id)}`);
    await card.locator(`[data-open="${SEED.node.id}"]`).click();
    await page.locator("#view-detail .link-row", { hasText: "Shipyard" }).first().click();
    await expect({ hash: `#view/${enc(SEED.yard.topic)}/trace/${enc(SEED.yard.ship)}`, title: "Shipyard", chip: "yard" }, "neighbour in another topic");
    await page.locator(`#cmp-nodes .node[data-id="${SEED.yard.dock}"]`).first().click();
    await expect({ hash: `#view/${enc(SEED.yard.topic)}/trace/${enc(SEED.yard.dock)}`, title: "Dockside", chip: "Dockside" }, "node in the new topic");
    if ((await read()).centre !== SEED.yard.dock) throw new Error(`canvas centre is ${(await read()).centre}`);
    await page.goBack();
    await expect({ hash: `#view/${enc(SEED.yard.topic)}/trace/${enc(SEED.yard.ship)}`, title: "Shipyard", chip: "Shipyard" }, "Back once");
    await page.goBack();
    await expect({ hash: `#view/${enc(SEED.topic)}/trace/${enc(SEED.node.id)}`, title: SEED.node.title, chip: SEED.node.title }, "Back twice");
    if ((await read()).mark !== "kept") throw new Error("Back remounted the view");
    await page.goForward();
    await expect({ hash: `#view/${enc(SEED.yard.topic)}/trace/${enc(SEED.yard.ship)}`, title: "Shipyard", chip: "Shipyard" }, "Forward");
    await page.keyboard.press("Escape");
    await page.keyboard.press("Escape");
    await expect({ hash: `#view/${enc(SEED.yard.topic)}`, title: "yard", chip: "yard" }, "Escape clears the selection and keeps the scope");
  });

  await step("a live refresh that was loading during a click keeps the canvas on the clicked node", page, async () => {
    const enc = encodeURIComponent;
    const sel = () => page.evaluate(() => document.querySelector("#cmp-nodes .node.sel")?.getAttribute("data-id") || "");
    const depth = () => page.evaluate(() => history.state?.vinc ?? 0);
    let hold = null, held = 0;
    let saw;
    const seen = new Promise((r) => { saw = r; });
    await page.route("**/graph?*", async (route) => {
      if (!hold) { await route.continue(); return; }
      held++; saw(); await hold; held--; await route.continue().catch(() => {});
    });
    try {
      await go(`#view/${enc(SEED.topic)}`);
      await page.locator(`#cmp-nodes .node[data-id="${SEED.node.id}"]`).first().waitFor({ state: "visible" });
      let release;
      hold = new Promise((r) => { release = r; });
      await call(sidecarBase, "/ingest", { owner: OWNER, nodes: [{ id: "concept:smoke-tide", type: "concept", title: "Tide", domain: SEED.topic }] });
      await page.evaluate(() => dispatchEvent(new Event("focus")));
      await seen;
      const before = await depth();
      await page.locator(`#cmp-nodes .node[data-id="${SEED.node.id}"]`).first().click();
      await page.waitForFunction((id) => document.querySelector("#cmp-nodes .node.sel")?.getAttribute("data-id") === id, SEED.node.id);
      await page.evaluate(() => { document.querySelector("#cmp-nodes").dataset.smokeOld = "1"; });
      hold = null; release();
      await page.waitForFunction(() => { const g = document.querySelector("#cmp-nodes"); return !!g && !g.dataset.smokeOld; }, null, { timeout: 30_000 });
      if (held) throw new Error("the refresh request did not finish");
      if ((await sel()) !== SEED.node.id) throw new Error(`the refresh moved the canvas back to ${await sel()}`);
      if ((await depth()) !== before + 1) throw new Error("the refresh after a click changed the history depth");
    } finally {
      hold = null;
      await page.unroute("**/graph?*");
    }
  });

  await step("share sheet opens and closes", page, async () => {
    await go(`#view/trace/${encodeURIComponent(SEED.node.id)}`);
    await card.locator(`[data-open="${SEED.node.id}"]`).click();
    await page.locator("#view-detail #nd-share").waitFor({ state: "visible" });
    await page.locator("#view-detail #nd-share").click();
    await page.locator(".sheet-scrim").first().waitFor({ state: "visible" });
    await page.keyboard.press("Escape");
    await page.locator(".sheet-scrim").first().waitFor({ state: "detached" });
  });

  await step("settings opens its appearance pane", page, async () => {
    await go("#home");
    await page.locator("#rail-settings").click();
    const appearance = page.locator('[data-cat="appearance"]');
    await appearance.waitFor({ state: "visible" });
    await appearance.click();
    await page.locator("[data-theme-opt]").first().waitFor({ state: "visible" });
    await page.keyboard.press("Escape");
    await page.locator(".sheet-scrim").first().waitFor({ state: "detached" });
  });

  await step("job templates: pick one for a new team space and add one in space settings", page, async () => {
    const shots = resolve(process.env.VINC_TEMPLATE_SHOTS || join(out, "templates"));
    await mkdir(shots, { recursive: true });
        const forward = async (route, path, search) => {
      const r = await fetch(`${sidecarBase}${path}${search}`, { method: route.request().method(),
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: route.request().method() === "POST" ? route.request().postData() : undefined });
      return route.fulfill({ status: r.status, contentType: "application/json", body: await r.text() });
    };
    const applied = [], teamBodies = [];
    const json = (route, body, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    const fp = "c".repeat(64), run = { id: "", name: "Harbour team", topic: SEED.topic, fingerprint: fp, team: "team-harbour", state: "prepared" };
    const web = await browser.newContext({ viewport: { width: 1280, height: 720 } });
    await web.addCookies([{ name: "vinc-csrf", value: "smoke", domain: "web.localhost", path: "/" }]);
    await web.addInitScript(() => { if (!localStorage.getItem("vinc.lang")) localStorage.setItem("vinc.lang", "en"); });
    await web.route("**/*", async (route) => {
      const u = new URL(route.request().url());
      if (u.hostname !== "web.localhost") {
        if (["127.0.0.1", "localhost"].includes(u.hostname) || u.protocol === "data:" || u.protocol === "blob:") return route.continue();
        problems.push(`web request outside loopback: ${u.href}`);
        return route.abort();
      }
      const p = u.pathname;
      if (!p.startsWith("/api/")) return route.continue();
      if (p === "/api/me") return json(route, { user: { email: "smoke@example.test" } });
      if (p === "/api/teams") {
        if (route.request().method() === "POST") teamBodies.push(JSON.parse(route.request().postData() || "{}"));
        return json(route, { teams: [] });
      }
      if (p === "/api/graph/conversion/capabilities") return json(route, { enabled: true, subject: "smoke", pending: null });
      if (p === "/api/graph/conversion/preflight")
        return json(route, { ready: true, topic: SEED.topic, fingerprint: fp, counts: { Concept: 2 }, documents: 1, blockers: [] });
      if (p === "/api/graph/conversion/runs") { run.id = JSON.parse(route.request().postData()).id; return json(route, { ...run }); }
      if (p.endsWith("/resume")) { run.state = "active"; return json(route, { ...run }); }
      if (p.startsWith("/api/graph/conversion/runs/")) return json(route, { ...run });
      if (p === "/api/graph/template/apply") {
        applied.push({ team: u.searchParams.get("team"), body: JSON.parse(route.request().postData() || "{}") });
        return json(route, { kind: "template.apply", executed: true, created: ["concept:a", "concept:b"], skipped: [], graph_md: "created" });
      }
      if (p.startsWith("/api/graph/")) {
        const q = new URLSearchParams(u.search); q.delete("team");
        return forward(route, p.slice("/api/graph".length), q.toString() ? `?${q}` : "");
      }
      return json(route, { error: "not_found" }, 404);
    });
    const wp = await web.newPage();
    wp.on("pageerror", (e) => problems.push(`web page uncaught: ${e.message}`));
    wp.setDefaultTimeout(STEP_MS);
    const webBase = base.replace("127.0.0.1", "web.localhost");
    try {
      for (const [w, h] of [[1280, 720], [390, 844]]) {
        await wp.setViewportSize({ width: w, height: h });
        run.state = "prepared";
        await wp.goto(`${webBase}/#home`);
        await wp.evaluate(() => { for (const k of Object.keys(sessionStorage)) if (k.startsWith("vinc.topic-conversion.")) sessionStorage.removeItem(k); });
        await wp.locator("#lnb").waitFor({ state: "attached" });
        await wp.evaluate(() => document.querySelector("#rail-settings")?.click());
        await wp.locator('[data-cat="spaces"]').click();
        const tpl = wp.locator("#conversion-template");
        await tpl.locator('input[name="conversion-tpl"]').first().waitFor({ state: "visible" });
        const ids = await tpl.locator('input[name="conversion-tpl"]').evaluateAll((els) => els.map((e) => e.value));
        if (!ids.includes("general") || !ids.includes("research")) throw new Error(`conversion template list ${JSON.stringify(ids)}`);
        if (await tpl.locator('input[value="general"]').isChecked() !== true) throw new Error("General is not the default");
        await tpl.locator('label.tpl-opt:has(input[value="research"])').click();
        await tpl.locator('input[value="research"]:checked').waitFor({ state: "attached" });
        await wp.locator("#conversion-topic").fill(SEED.topic);
        await wp.locator("#conversion-name").fill("Harbour team");
        await wp.locator("#conversion-check").click();
        await wp.locator("#conversion-consent").check();
        await tpl.scrollIntoViewIfNeeded();
        await wp.screenshot({ path: join(shots, `new-team-template-${w}x${h}.png`) });
        await wp.locator("#conversion-prepare").click();
        await wp.locator("#conversion-resume").click();
        await wp.locator("#conversion-open").waitFor({ state: "visible" });
        await wp.waitForFunction(() => /^Added 3 new items\.$/.test(document.querySelector("#conversion-template-status")?.textContent || ""));
        await wp.locator("#conversion-template-status").scrollIntoViewIfNeeded();
        await wp.screenshot({ path: join(shots, `new-team-template-applied-${w}x${h}.png`) });
        const last = applied.at(-1);
        if (!last || last.team !== "team-harbour" || last.body.template !== "research") throw new Error(`template apply ${JSON.stringify(applied)}`);
        const add = wp.locator("#template-add");
        await add.locator('input[name="tpl-add"]').first().waitFor({ state: "visible" });
        if (await add.locator('input[value="general"]').count()) throw new Error("Add job template lists General");
        if (await add.locator('input[name="tpl-add"]:checked').count() || !(await add.locator("#tpl-add-go").isDisabled())) throw new Error("Add job template starts with a choice");
        await add.locator('label.tpl-opt:has(input[value="planning"])').click();
        await add.locator("#tpl-add-go").click();
        await wp.waitForFunction(() => /^Added 3 new items\.$/.test(document.querySelector("#tpl-add-status")?.textContent || ""));
        await add.scrollIntoViewIfNeeded();
        await wp.screenshot({ path: join(shots, `space-settings-template-${w}x${h}.png`) });
        await wp.keyboard.press("Escape");
      }
      if (applied.length !== 4 || applied[1].body.template !== "planning") throw new Error(`template applies ${JSON.stringify(applied)}`);
      say(`template applies ${JSON.stringify(applied.map((a) => [a.team, a.body.template]))}; team posts ${teamBodies.length}`);
    } catch (e) {
      await wp.screenshot({ path: join(shots, "debug-web.png") }).catch(() => {});
      throw new Error(`${e.message} at ${wp.url()} ${problems.join(" | ")}`);
    } finally {
      await web.close();
    }
    await go("#home");
    await page.locator("#rail-settings").click();
    await page.locator('[data-cat="spaces"]').click();
    const local = page.locator("#template-add");
    await local.locator('input[name="tpl-add"]').first().waitFor({ state: "visible" });
    if (await local.locator('input[value="secret"], input[value="draft"]').count()) throw new Error("a draft template is listed");
    await local.locator('label.tpl-opt:has(input[value="research"])').click();
    await local.locator("#tpl-add-go").click();
    await page.waitForFunction(() => /^Added \d+ new item/.test(document.querySelector("#tpl-add-status")?.textContent || ""));
    await local.locator("#tpl-add-go").click();
    await page.waitForFunction(() => /already in this space/.test(document.querySelector("#tpl-add-status")?.textContent || ""));
    say(`local sidecar answer: ${await local.locator("#tpl-add-status").innerText()}`);
    for (const [w, h] of [[1280, 720], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      await local.scrollIntoViewIfNeeded();
      await page.screenshot({ path: join(shots, `local-space-settings-template-${w}x${h}.png`) });
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.keyboard.press("Escape");
    await page.locator(".sheet-scrim").first().waitFor({ state: "detached" });
  });

  await step("the sidebar keeps one topic tree and returns from the agents page to the remembered view", page, async () => {
    await go(`#home/topic/${encodeURIComponent(SEED.topic)}`);
    await page.locator("#tb-to-graph").click();
    await page.locator("#tb-to-graph[aria-pressed=true]").waitFor({ state: "attached" });
    const order = await page.evaluate(() => [...document.querySelector("#lnb").children].map((e) => e.id || e.className));
    say(`lnb order ${JSON.stringify(order)}`);
    await page.locator("#lnb-agents-row").click();
    await page.waitForFunction(() => location.hash.startsWith("#home/agents"));
    await page.locator("#lnb-agents-row[aria-current=page]").waitFor({ state: "attached" });
    await page.locator("#tb-to-graph[data-remembered]").waitFor({ state: "attached" });
    await page.locator("body").click({ position: { x: 900, y: 600 } }).catch(() => {});
    await page.keyboard.press("3");
    await page.waitForTimeout(200);
    if (!(await page.evaluate(() => location.hash)).startsWith("#home/agents")) throw new Error("key 3 left the agents page");
    if (process.env.VINC_LNB_SHOTS) {
      const dir = resolve(process.env.VINC_LNB_SHOTS);
      await mkdir(dir, { recursive: true });
      for (const [w, h] of [[1440, 900], [390, 844]]) {
        await page.setViewportSize({ width: w, height: h });
        await page.waitForTimeout(300);
        if (w < 901) await page.locator("#tb-shell-toggle").click();
        await page.waitForTimeout(300);
        await page.screenshot({ path: join(dir, `lnb-${w}x${h}-agents-graph-remembered.png`) });
        if (w < 901) await page.locator("#tb-shell-toggle").click();
      }
      await page.setViewportSize({ width: 1440, height: 900 });
    }
    await page.locator("#tb-to-graph").click();
    await page.waitForFunction(() => location.hash.startsWith("#view"));
    await page.locator("#tb-to-docs").click();
    await page.waitForFunction(() => location.hash.startsWith("#home"));
    await page.locator("#lnb-agents-row").click();
    await page.waitForFunction(() => location.hash.startsWith("#home/agents"));
    await page.locator("#tb-to-docs[data-remembered]").waitFor({ state: "attached" });
    if (process.env.VINC_LNB_SHOTS) {
      const dir = resolve(process.env.VINC_LNB_SHOTS);
      for (const [w, h] of [[1440, 900], [390, 844]]) {
        await page.setViewportSize({ width: w, height: h });
        await page.waitForTimeout(300);
        if (w < 901) await page.locator("#tb-shell-toggle").click();
        await page.waitForTimeout(300);
        await page.screenshot({ path: join(dir, `lnb-${w}x${h}-agents-docs-remembered.png`) });
        if (w < 901) await page.locator("#tb-shell-toggle").click();
      }
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.locator("#tb-shell-toggle").click();
      await page.waitForTimeout(300);
      await page.screenshot({ path: join(dir, "lnb-1440x900-collapsed-strip.png") });
      await page.locator("#tb-shell-toggle").click();
    }
    await page.keyboard.press("2");
    await page.waitForFunction(() => location.hash.startsWith("#view"));
    await page.locator("#view-canvas").waitFor({ state: "attached" });
    const before = await page.evaluate(() => { window.__mount = document.querySelector("#view-canvas"); return location.hash; });
    const row = page.locator(`#lnb-body .lnb-group[data-group="${SEED.topic}"]`);
    await row.waitFor({ state: "visible" });
    const fold = page.locator(`#lnb-body [data-nfold="${SEED.topic}"]`);
    if (await fold.count()) {
      if (await page.locator(`#lnb-body .lnb-node[data-nodeid="${SEED.node.id}"]`).count() === 0) await fold.click();
      await page.locator(`#lnb-body .lnb-node[data-nodeid="${SEED.node.id}"]`).click();
      await page.waitForFunction((b) => location.hash !== b, before);
      if (!(await page.evaluate(() => window.__mount === document.querySelector("#view-canvas")))) throw new Error("the node row remounted the graph");
    } else say("no node group in the seed topic");
  });

  await step("agents board lists the seeded role", page, async () => {
    await go("#home");
    await page.locator('#lnb-agents-row').click();
    await page.locator(".agent-card", { hasText: SEED.role.jobTitle }).first().waitFor({ state: "visible" });
  });

  await step("the role editor shows what a role leaves as node shapes with one line labels", page, async () => {
    await page.setViewportSize({ width: 360, height: 800 });
    for (const lang of ["ko", "en"]) {
      await page.evaluate((l) => localStorage.setItem("vinc.lang", l), lang);
      await page.reload();
      await page.locator('[role="tab"][data-tab="procedures"]').click();
      await page.locator(`#am-panel-procedures .am-row[data-id="${SEED.procedure.id}"]`).click();
      const group = page.locator(".am-side #pe-writes_graph");
      await group.scrollIntoViewIfNeeded();
      const kinds = await group.evaluate((fs) => [...fs.querySelectorAll(".pe-kind")].map((it) => {
        const text = it.querySelector(":scope > span"), mark = it.querySelector("svg.cmp-mk");
        const range = document.createRange(); range.selectNodeContents(text);
        const tops = new Set([...range.getClientRects()].map((r) => Math.round(r.top)));
        const t = text.getBoundingClientRect(), m = mark?.getBoundingClientRect();
        return { kind: it.dataset.kind, on: !it.classList.contains("off"), label: text.textContent, lines: tops.size,
          beside: !!m && m.width > 0 && m.right <= t.left && Math.abs(m.top + m.height / 2 - (t.top + t.height / 2)) < t.height };
      }));
      const want = ["episode", "record", "decision", "concept"];
      if (kinds.map((k) => k.kind).join() !== want.join()) throw new Error(`${lang}: kinds shown ${JSON.stringify(kinds)}`);
      for (const k of kinds) {
        if (k.on !== SEED.procedure.leaves.includes(k.kind)) throw new Error(`${lang}: ${k.kind} shown ${k.on ? "on" : "off"}`);
        if (k.lines !== 1) throw new Error(`${lang}: the label "${k.label}" runs over ${k.lines} lines`);
        if (!k.beside) throw new Error(`${lang}: the ${k.kind} node shape is not beside its label`);
      }
    }
    const record = page.locator('.am-side #pe-writes_graph .pe-kind[data-kind="record"]');
    const lit = () => record.evaluate((it) => !it.classList.contains("off") && !it.querySelector('svg [fill="none"]'));
    await record.click();
    if (!await lit()) throw new Error("turning record on did not fill its node shape");
    await record.click();
    if (await lit()) throw new Error("turning record off left its node shape filled");
    await page.evaluate(() => localStorage.setItem("vinc.lang", "en"));
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.reload();
  });

  await step("the Agent screen lists each host it resolves, edits one host override and saves past notices", page, async () => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate((x) => { location.hash = x; }, `#home/agents/${encodeURIComponent(SEED.role.id)}`);
    const rows = page.locator(".ae-hosts tr[data-host-line]");
    await rows.first().waitFor({ state: "visible" });
    await page.locator("#ae-eval :is(.eval-note, .eval-card, .eval-run)").first().waitFor({ state: "attached" });
    await page.locator(".ae-rels :is(.agent-rels, .hint)").first().waitFor({ state: "attached" });
    const lines = await rows.evaluateAll((els) => els.map((r) => ({ id: r.dataset.hostLine, cells: r.querySelectorAll("td").length,
      states: [...r.querySelectorAll("[data-state]")].map((b) => b.dataset.state) })));
    if (!lines.length || lines.some((l) => l.cells < 4 || !l.states.length)) throw new Error(`host rows ${JSON.stringify(lines)}`);
    const known = new Set(["enforced", "global_only", "none", "unverified", "text_only"]);
    if (lines.some((l) => l.states.some((s) => !known.has(s)))) throw new Error(`unknown host state ${JSON.stringify(lines)}`);
    const first = lines[0].id;
    await page.locator(`[data-override="${first}"]`).click();
    const form = page.locator(`[data-override-form="${first}"]`);
    await form.locator('[data-o="calls"]').fill("33");
    await form.locator('button[type="submit"]').click();
    await page.locator(`tr[data-host-line="${first}"] .ae-differs`).waitFor({ state: "visible" });
    const layer = await call(sidecarBase, `/roles/hosts?owner=${encodeURIComponent(OWNER)}`);
    const got = (layer?.hosts || []).find((h) => h?.id === first)?.agents?.[SEED.role.id];
    if (got?.model_calls !== 33) throw new Error(`override not in the ${first} adapter: ${JSON.stringify(got)}`);
    await page.locator("#ae-mission").fill("");
    await page.locator("#ae-save").click();
    await page.locator(".ae-check ul.ae-problems").waitFor({ state: "visible" });
    for (const text of ["Keep the tide log, first pass.", "Keep the tide log, second pass."]) {
      await page.locator("#ae-mission").fill(text);
      const fresh = page.waitForResponse((r) => r.url().includes("/node-context") && r.request().method() === "GET");
      await page.locator("#ae-save").click();
      await fresh;
      await page.locator(".ae-check p").first().waitFor({ state: "visible" });
      if (await page.locator(".ae-check .error-banner").count()) throw new Error(`save said ${await page.locator(".ae-check").innerText()}`);
    }
    const r = await call(sidecarBase, `/roles?owner=${encodeURIComponent(OWNER)}&role=${encodeURIComponent(SEED.role.id)}`);
    if (r?.node?.props?.mission !== "Keep the tide log, second pass.") throw new Error(`stored mission ${r?.node?.props?.mission}`);
    await page.evaluate(() => { location.hash = "#home/agents"; });
  });

  await step("the gate editor adds and saves the served kinds the app lacked", page, async () => {
    const open = async () => {
      await page.locator('[role="tab"][data-tab="procedures"]').click();
      await page.locator(`#am-panel-procedures .am-row[data-id="${SEED.procedure.id}"]`).click();
      await page.locator('[role="tab"][data-tab="checks"], .am-side #pe-gates').first().waitFor({ state: "attached" });
      return page.locator(".am-side #pe-gates");
    };
    const gates = await open();
    const lastRow = () => gates.locator(".ge-row").last();
    const add = async (kind) => { await gates.locator(".ge-add").click(); await lastRow().locator(".ge-type-pick").selectOption(kind); };
    await gates.locator(".ge-add").scrollIntoViewIfNeeded();
    await add("record_cited");
    await add("measurement_threshold");
    await lastRow().locator('.ge-arg[data-arg="measure"]').fill("coverage");
    await lastRow().locator('.ge-arg[data-arg="op"]').selectOption(">=");
    await lastRow().locator('.ge-arg[data-arg="value"]').fill("0.8");
    await add("approval_recorded");
    await lastRow().locator('.ge-arg[data-arg="step"]').fill("deploy");
    const fresh = page.waitForResponse((r) => r.url().includes("/node-context") && r.request().method() === "GET");
    await page.locator(".am-side #pe-save").click();
    await fresh;
    await page.reload();
    const again = await open();
    const kinds = await again.locator(".ge-row .ge-type-pick, .ge-row .ge-type").evaluateAll((els) => els.map((e) => e.value || e.textContent));
    for (const k of ["record_cited", "measurement_threshold", "approval_recorded"])
      if (!kinds.includes(k)) throw new Error(`the saved gates do not hold ${k}: ${JSON.stringify(kinds)}`);
  });

  if (process.env.VINC_GNB_SHOTS) await step("GNB screenshots and edges", page, async () => {
    const dir = resolve(process.env.VINC_GNB_SHOTS);
    const pages = [["doc", `#home/doc/${docId}`, ".home-doc"], ["graph", "#view", "#view-canvas .dial-bar-start"], ["agents", "#home/agents", ".am-main"]];
    const rows = [];
    for (const [w, h] of [[1440, 900], [1100, 800], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      for (const [name, hash, sel] of pages) {
        await page.evaluate((hsh) => { location.hash = hsh; }, hash);
        await page.waitForTimeout(1500);
        const m = await page.evaluate((sel) => {
          const s = document.querySelector("#tb-search").getBoundingClientRect();
          const el = document.querySelector(sel) ?? document.querySelector(".home");
          const cs = getComputedStyle(el), r = el.getBoundingClientRect();
          const a = { left: r.left + parseFloat(cs.paddingLeft), right: r.right - parseFloat(cs.paddingRight) };
          if (el.classList.contains("dial-bar-start")) { const c = document.querySelector("#surface").getBoundingClientRect(); const p = document.getElementById("docpane"); const pr = p && !p.hidden ? p.getBoundingClientRect() : null; a.left = r.left; a.right = (pr && pr.width ? Math.min(c.right, pr.left) : c.right) - 16; }
          return { anchor: el.className || el.id, fitted: document.getElementById("topbar").hasAttribute("data-fitted"), sl: s.left, sr: s.right, al: a.left, ar: a.right };
        }, sel);
        const file = join(dir, `${name}-${w}x${h}.png`);
        await page.screenshot({ path: file });
        rows.push({ page: name, w, h, ...m, dl: +(m.sl - m.al).toFixed(1), dr: +(m.sr - m.ar).toFixed(1), file });
      }
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    console.log("GNB-EDGES " + JSON.stringify(rows));
  });

  if (process.env.VINC_P9_SHOTS) await step("grouped search screenshots", page, async () => {
    const dir = resolve(process.env.VINC_P9_SHOTS);
    await mkdir(dir, { recursive: true });
    const pages = [["docs", "#home", "#surface .home"], ["graph", "#view", "#cmp-g #cmp-nodes .node"], ["agents", "#home/agents", ".am-main"]];
    for (const [w, h] of [[1440, 900], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      for (const [name, hash, sel] of pages) {
        await page.evaluate((hsh) => { location.hash = hsh; }, hash);
        await page.locator(sel).first().waitFor({ state: "visible" });
        const q = page.locator("#tb-q");
        await q.fill("");
        await q.fill(SEED.query);
        await page.locator("#tb-results .tb-row").first().waitFor({ state: "visible" });
        await page.screenshot({ path: join(dir, `${name}-${w}x${h}.png`) });
        await q.fill("");
        await q.press("Escape");
      }
      await page.evaluate((q) => { location.hash = `#search/${encodeURIComponent(q)}`; }, SEED.query);
      await page.locator("#search-body .search-groups [data-hit]").first().waitFor({ state: "visible" });
      await page.screenshot({ path: join(dir, `search-page-${w}x${h}.png`) });
    }
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  const longDoc = await call(sidecarBase, "/doc/put", { owner: OWNER, title: "Smoke shore log", topic: SEED.topic,
    text: `# Smoke shore log\n\n${Array.from({ length: 60 }, (_, i) => `Entry ${i + 1}: the tide turned at the breakwater.`).join("\n\n")}\n\nThe last line of the shore log.\n` });
  const drawerState = () => page.evaluate(() => {
    const l = document.getElementById("lnb"), r = l.getBoundingClientRect();
    return { open: document.getElementById("shell").dataset.lnb === "open", seen: getComputedStyle(l).visibility === "visible" && r.right > 0 && r.width > 0 };
  });
  const waitDrawer = (open) => page.waitForFunction((o) => {
    const l = document.getElementById("lnb"), r = l.getBoundingClientRect();
    const cs = getComputedStyle(l), seen = cs.visibility === "visible" && r.left >= 0 && cs.transform === "none";
    return (document.getElementById("shell").dataset.lnb === "open") === o && (o ? seen : cs.visibility === "hidden");
  }, open);
  const lastLineGap = async () => {
    await page.locator(".home-doc").getByText("Entry 1:").first().waitFor({ state: "visible" });
    await page.waitForFunction(() => {
      for (const e of document.querySelectorAll("#surface, #surface *")) if (e.scrollHeight > e.clientHeight + 1) e.scrollTop = e.scrollHeight;
      return [...document.querySelectorAll(".home-doc *")].some((e) => e.textContent.trim() === "The last line of the shore log.");
    }, null, { polling: 250 });
    return page.evaluate(() => {
      const p = [...document.querySelectorAll(".home-doc *")].reverse().find((e) => e.textContent.trim() === "The last line of the shore log.");
      for (let e = p.parentElement; e; e = e.parentElement) if (e.scrollHeight > e.clientHeight + 1) e.scrollTop = e.scrollHeight;
      p.scrollIntoView({ block: "end" });
      const bar = document.getElementById("bbar").getBoundingClientRect();
      return Math.round(bar.top - p.getBoundingClientRect().bottom);
    });
  };

  await step("narrow widths use a drawer and a bottom bar", page, async () => {
    for (const [w, h] of [[390, 844], [820, 1180]]) {
      await page.setViewportSize({ width: w, height: h });
      await go("#home");
      await page.locator("#bbar #bb-nav .bb-name").waitFor({ state: "visible" });
      await waitDrawer(false);
      const order = await page.evaluate(() => [...document.querySelectorAll("#bbar > *")]
        .filter((e) => e.getBoundingClientRect().width > 0)
        .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left).map((e) => e.id));
      if (order.join() !== "bb-nav,bb-agents,bb-switch,bb-search") throw new Error(`${w}: bar order ${order}`);
      if ((await drawerState()).seen) throw new Error(`${w}: a collapsed strip is showing`);
      await page.locator("#bb-nav").click();
      await waitDrawer(true);
      const tops = await page.evaluate(() => ["lnb-top", "lnb-agents-row", "lnb-view", "lnb-foot"].map((id) => document.getElementById(id).getBoundingClientRect().top));
      if (tops.some((t, i) => i && t <= tops[i - 1])) throw new Error(`${w}: drawer order ${tops}`);
      await page.waitForFunction(() => !!document.activeElement?.closest("#lnb"));
      await page.keyboard.press("Escape");
      await waitDrawer(false);
      await page.waitForFunction(() => document.activeElement?.id === "bb-nav");
      await page.locator("#bb-nav").click();
      await waitDrawer(true);
      await page.locator("#lnb-agents-row").click();
      await page.waitForFunction(() => location.hash === "#home/agents");
      await waitDrawer(false);
      await page.locator("#bb-nav").click();
      await waitDrawer(true);
      await page.locator("#lnb-agents-row").click();
      await waitDrawer(false);
      if (await page.evaluate(() => location.hash) !== "#home/agents") throw new Error(`${w}: the agents row left the agents page`);
      await go("#home");
      await page.locator("#surface .home").first().waitFor({ state: "visible" });
      await page.evaluate(() => { window.__drawerSeen = false; new MutationObserver(() => { if (document.getElementById("shell").dataset.lnb === "open") window.__drawerSeen = true; }).observe(document.getElementById("shell"), { attributes: true }); });
      await page.locator("#bb-agents").click();
      await page.locator(".am-main").first().waitFor({ state: "visible" });
      if (await page.evaluate(() => window.__drawerSeen)) throw new Error(`${w}: the agents button opened the drawer`);
      await page.locator("#bb-search").click();
      await page.waitForFunction(() => document.activeElement?.id === "tb-q");
      await page.locator("#tb-q").fill(SEED.query);
      await page.locator("#tb-results .tb-row").first().waitFor({ state: "visible" });
      const res = await page.evaluate(() => { const r = document.getElementById("tb-results").getBoundingClientRect(), q = document.getElementById("tb-q").getBoundingClientRect(); return { l: r.left, r: r.right, top: r.top, qb: q.bottom }; });
      if (res.r - res.l < w - 64 || res.top < res.qb - 1) throw new Error(`${w}: results ${JSON.stringify(res)}`);
      await page.locator("#tb-q").fill("");
      await page.locator("#tb-q").press("Escape");
      if (w === 390) {
        await go(`#home/doc/${longDoc.doc_id}`);
        const gap = await lastLineGap();
        if (gap < 0) throw new Error(`the bar covers the last line by ${-gap} px`);
      }
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await go("#home");
    await page.locator("#surface .home").first().waitFor({ state: "visible" });
    if (await page.locator("#bbar").isVisible()) throw new Error("the bottom bar shows at 1440 px");
  });

  if (process.env.VINC_P10_SHOTS) await step("narrow drawer screenshots", page, async () => {
    const dir = resolve(process.env.VINC_P10_SHOTS);
    await mkdir(dir, { recursive: true });
    const gaps = {};
    for (const [w, h] of [[390, 844], [600, 900], [820, 1180]]) {
      await page.setViewportSize({ width: w, height: h });
      const tag = `${w}x${h}`;
      await go(`#home/doc/${docId}`);
      await page.locator(".home-doc").first().waitFor({ state: "visible" });
      await waitDrawer(false);
      await page.screenshot({ path: join(dir, `drawer-closed-${tag}.png`) });
      await page.locator("#bb-nav").click();
      await waitDrawer(true);
      await page.waitForTimeout(400);
      await page.screenshot({ path: join(dir, `drawer-open-${tag}.png`) });
      await page.keyboard.press("Escape");
      await waitDrawer(false);
      await page.locator("#bb-agents").click();
      await page.locator(".am-main").first().waitFor({ state: "visible" });
      await page.screenshot({ path: join(dir, `agents-${tag}.png`) });
      await page.locator("#bb-search").click();
      await page.locator("#tb-q").fill(SEED.query);
      await page.locator("#tb-results .tb-row").first().waitFor({ state: "visible" });
      await page.screenshot({ path: join(dir, `search-open-${tag}.png`) });
      await page.locator("#tb-q").fill("");
      await page.locator("#tb-q").press("Escape");
      await go(`#home/doc/${longDoc.doc_id}`);
      gaps[tag] = await lastLineGap();
      await page.screenshot({ path: join(dir, `long-doc-end-${tag}.png`) });
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await go(`#home/doc/${docId}`);
    await page.locator(".home-doc").first().waitFor({ state: "visible" });
    await page.screenshot({ path: join(dir, "bar-hidden-1440x900.png") });
    console.log("P10-GAPS " + JSON.stringify(gaps));
  });

  await step("the desktop host rows and the Agent screen status line follow role sync", page, async () => {
    const shots = process.env.VINC_ROLE_SYNC_SHOTS ? resolve(process.env.VINC_ROLE_SYNC_SHOTS) : "";
    if (shots) await mkdir(shots, { recursive: true });
    const shell = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    await shell.addInitScript(({ token, port }) => {
      window.__VINC_SIDECAR_TOKEN__ = token;
      if (!localStorage.getItem("vinc.lang")) localStorage.setItem("vinc.lang", "en");
      const calls = [];
      let applied = false;
      const hosts = [
        { id: "claude-code", label: "Claude Code", available: true, syncable: true, enabled: true, dirs: ["/home/me/project"] },
        { id: "agents-md", label: "AGENTS.md section", available: true, syncable: true, enabled: false, dirs: [] },
        { id: "skill", label: "SKILL.md", available: true, syncable: true, enabled: false, dirs: [] },
      ];
      const answer = (cmd, args) => {
        if (cmd === "sidecar_conn") return { port, token };
        if (cmd === "hosts_list") return JSON.stringify({ kind: "host_list", hosts });
        if (cmd === "roles_sync") {
          if (!args?.check) applied = true;
          const status = args?.check ? (applied ? "unchanged" : "stale") : "written";
          return JSON.stringify({ kind: "role_sync", hosts: [{ host: "claude-code", dir: "/home/me/project", status }] });
        }
        if (cmd === "sidecar_alive") return true;
        if (cmd === "secret_available") return false;
        if (cmd === "cli_link_status") return { linked: false };
        return null;
      };
      let cb = 0;
      window.__vincShellCalls = calls;
      window.__TAURI_INTERNALS__ = {
        invoke: async (cmd, args) => { calls.push([cmd, args || {}]); return answer(cmd, args); },
        transformCallback: () => ++cb, unregisterCallback: () => {}, convertFileSrc: (p) => p,
        metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main" } },
      };
    }, { token, port: Number(new URL(sidecarBase).port) });
    const sp = await shell.newPage();
    sp.on("pageerror", (e) => problems.push(`shell page uncaught: ${e.message}`));
    sp.on("console", (m) => { if (m.type() === "error") problems.push(`shell page console error: ${m.text()}`); });
    try {
      const shellBase = base.replace("127.0.0.1", "tauri.localhost");
      for (const [w, h] of [[1440, 900], [390, 844]]) {
        await sp.setViewportSize({ width: w, height: h });
        await sp.goto(`${shellBase}/#home/agents`);
        const here = sp.getByRole("button", { name: "Use on this device" });
        await sp.locator(".role-sync-line").or(here).first().waitFor({ state: "visible", timeout: 20000 });
        if (await here.isVisible()) {
          await here.click();
          await sp.evaluate(() => { location.hash = "#home/agents"; });
        }
        const line = sp.locator(".role-sync-line[data-state]");
        await line.waitFor({ state: "visible", timeout: 20000 }).catch(async (e) => {
          if (shots) await sp.screenshot({ path: join(shots, "debug.png") });
          throw new Error(`${e.message} ${problems.join(" | ")} ${await sp.evaluate(() => JSON.stringify(window.__vincShellCalls))}`);
        });
        const now = sp.locator('.role-sync-line [data-sync="now"]');
        await now.waitFor({ state: "visible" });
        if (shots) await sp.screenshot({ path: join(shots, `agent-status-line-stale-${w}x${h}.png`) });
        await now.click();
        await sp.locator('.role-sync-line[data-state="done"]').waitFor({ state: "visible" });
        if (shots) await sp.screenshot({ path: join(shots, `agent-status-line-done-${w}x${h}.png`) });
        const exp = sp.locator('.agent-card [data-act="export"]:visible').first();
        if (!await exp.count()) {
          const tab = sp.locator('[role="tab"][data-tab="agents"]');
          if (await tab.count()) await tab.click();
        }
        await exp.waitFor({ state: "visible", timeout: 20000 });
        await exp.click();
        await sp.locator('.rx-row[data-host="claude-code"][aria-checked="true"]').waitFor({ state: "visible", timeout: 20000 });
        const main = sp.locator("#rx-main");
        await sp.waitForFunction(() => document.querySelector("#rx-main")?.textContent === "Install", null, { timeout: 20000 });
        if (await sp.locator("#rx-download").isHidden()) throw new Error("install mode hides the download action");
        if (!/home\/me\/project/.test(await sp.locator(".rx-summary").innerText())) throw new Error("install mode does not name the host folder");
        if (shots) await sp.screenshot({ path: join(shots, `export-install-${w}x${h}.png`) });
        await main.click();
        await sp.waitForFunction(() => /Installed/.test(document.querySelector(".rx-note")?.textContent || ""), null, { timeout: 20000 });
        const synced = await sp.evaluate(() => window.__vincShellCalls.some(([c, a]) => c === "roles_sync" && a?.host === "claude-code" && !a?.check));
        if (!synced) throw new Error("Install did not run role sync for the host");
        await sp.locator('.rx-row[data-host="codex"]').click();
        await sp.waitForFunction(() => document.querySelector("#rx-main")?.textContent === "Download", null, { timeout: 20000 });
        await sp.keyboard.press("Escape");
        await sp.locator(".rx-sheet").waitFor({ state: "detached", timeout: 10000 }).catch(() => {});
        await sp.evaluate(() => { localStorage.removeItem("vinc.roleSync.auto"); });
        await sp.evaluate(() => { document.querySelector("#rail-settings")?.click(); });
        const apps = sp.locator('[data-cat="apps"]');
        await apps.first().waitFor({ state: "attached" });
        await apps.first().evaluate((el) => el.click());
        await sp.locator('#host-screen .host-list-row[data-host="claude-code"]').waitFor({ state: "visible", timeout: 20000 });
        const pick = sp.locator('#role-hosts [data-host-pick="claude-code"]');
        await pick.waitFor({ state: "visible" });
        const auto = sp.locator("#role-auto");
        if (await auto.isChecked()) throw new Error("apply on save starts on");
        if (shots) {
          await pick.evaluate((el) => el.scrollIntoView({ block: "center" }));
          await sp.screenshot({ path: join(shots, `settings-host-rows-${w}x${h}.png`) });
        }
        const screen = sp.locator("#host-screen");
        await screen.locator('.host-list-row[data-host="claude-code"]').waitFor({ state: "visible", timeout: 20000 });
        for (const id of ["codex", "cursor", "antigravity"])
          await screen.locator(`.host-list-row[data-host="${id}"]`).waitFor({ state: "attached" });
        const effort = screen.locator('[data-host-detail="cursor"] tr[data-field="effort"]');
        await effort.waitFor({ state: "attached" });
        if (await effort.getAttribute("data-state") !== "unverified") throw new Error("the cursor effort field is no longer unchecked");
        if ((await effort.locator("code").textContent()) !== "—") throw new Error("an unchecked field shows a key");
        if (/Enforced/.test(await effort.textContent())) throw new Error("an unchecked field reads as enforced");
        const ccEffort = screen.locator('[data-host-detail="claude-code"] tr[data-field="effort"]');
        await ccEffort.waitFor({ state: "visible" });
        if ((await ccEffort.locator("code").innerText()) !== "effort") throw new Error("the measured Claude Code effort field shows no key");
        const form = screen.locator('[data-host-edit="claude-code"]');
        for (const k of ["builtin_defaults", "handback"])
          if (await form.locator(`[data-hook="${k}"]`).isChecked()) throw new Error(`hook ${k} starts on`);
        if (w === 1440) {
          await form.locator('[data-map="model"][data-k="strong"]').fill("bad value");
          await form.locator('button[type="submit"]').click();
          await form.locator(".host-edit-note .error-banner").waitFor({ state: "visible" });
          await form.locator('[data-map="model"][data-k="strong"]').fill("opus");
          await form.locator("[data-agent-add]").click();
          const row = form.locator("[data-agent-row]").last();
          await row.locator('[data-a="id"]').selectOption(SEED.role.id);
          await row.locator('[data-a="calls"]').fill("40");
          await form.locator('button[type="submit"]').click();
          const again = screen.locator('[data-host-edit="claude-code"]');
          await again.locator(".host-edit-note", { hasText: "Saved" }).waitFor({ state: "visible" });
          await sp.keyboard.press("Escape");
          await sp.locator("#host-screen").waitFor({ state: "detached" });
          await sp.evaluate(() => { document.querySelector("#rail-settings")?.click(); });
          await apps.first().waitFor({ state: "visible" });
          await apps.first().evaluate((el) => el.click());
          const kept = sp.locator('#host-screen [data-host-edit="claude-code"]');
          await kept.locator("[data-agent-row]").first().waitFor({ state: "visible", timeout: 20000 });
          await kept.locator('[data-agent-row] [data-a="calls"]').first().fill("30");
          await kept.locator('button[type="submit"]').click();
          await sp.locator('#host-screen [data-host-edit="claude-code"] .host-edit-note', { hasText: "Saved" }).waitFor({ state: "visible" });
          if (await sp.locator('#host-screen [data-host-edit="claude-code"] [data-agent-row] [data-a="calls"]').first().inputValue() !== "30") throw new Error("a second save did not land");
          await sp.locator('#host-screen [data-host-edit="claude-code"] [data-agent-row] [data-a="calls"]').first().fill("40");
          await sp.locator('#host-screen [data-host-edit="claude-code"] button[type="submit"]').click();
          await sp.locator('#host-screen [data-host-edit="claude-code"] .host-edit-note', { hasText: "Saved" }).waitFor({ state: "visible" });
          if (await kept.locator('[data-agent-row] [data-a="calls"]').first().inputValue() !== "40") throw new Error("the role override did not survive reopening");
          if (await kept.locator('[data-map="model"][data-k="strong"]').inputValue() !== "opus") throw new Error("the model map did not survive reopening");
        }
        if (shots) {
          await sp.locator("#host-screen").evaluate((el) => el.scrollIntoView({ block: "start" }));
          await sp.screenshot({ path: join(shots, `host-screen-admin-${w}x${h}.png`) });
          await sp.locator('#host-screen [data-host-edit="claude-code"]').evaluate((el) => el.scrollIntoView({ block: "start" }));
          await sp.screenshot({ path: join(shots, `host-screen-admin-edit-${w}x${h}.png`) });
        }
        if (w === 390) {
          const kept = sp.locator('#host-screen [data-host-edit="claude-code"]');
          await kept.locator("[data-agent-reset]").first().click();
          await kept.locator('button[type="submit"]').click();
          await sp.locator('#host-screen [data-host-edit="claude-code"] .host-edit-note', { hasText: "Saved" }).waitFor({ state: "visible" });
          if (await sp.locator('#host-screen [data-host-edit="claude-code"] [data-agent-row]').count()) throw new Error("reset to default left the override");
          await sp.locator('#host-screen [data-host-edit="claude-code"] [data-host-reset]').click();
          await sp.locator('#host-screen [data-host-edit="claude-code"] .host-edit-note', { hasText: "Saved" }).waitFor({ state: "visible" });
          if (await sp.locator('#host-screen [data-host-edit="claude-code"] [data-map="model"][data-k="strong"]').inputValue() !== "") throw new Error("reset all left the model map");
        }
        await sp.keyboard.press("Escape");
      }
      const calls = await sp.evaluate(() => window.__vincShellCalls.map(([c]) => c));
      if (!calls.includes("hosts_list") || !calls.includes("roles_sync")) throw new Error(`shell calls ${calls.join(",")}`);
    } finally {
      await shell.close();
    }
  });

  await step("no late errors", page, async () => {
    await page.waitForLoadState("networkidle");
  });
  await step("an empty space shows the connect panel instead of repeating the top bar actions", page, async () => {
    const empty = await browser.newContext({ viewport: { width: 1280, height: 720 } });
    try {
      await empty.addInitScript(({ token }) => {
        window.__VINC_SIDECAR_TOKEN__ = token;
        localStorage.setItem("vinc.owner", "tenant:smoke-empty");
        if (!localStorage.getItem("vinc.lang")) localStorage.setItem("vinc.lang", "en");
      }, { token });
      await empty.route("**/*", (route) => {
        const u = new URL(route.request().url());
        if (["127.0.0.1", "localhost"].includes(u.hostname) || u.protocol === "data:" || u.protocol === "blob:")
          return route.continue();
        problems.push(`request outside loopback: ${u.href}`);
        return route.abort();
      });
      await empty.grantPermissions(["clipboard-read", "clipboard-write"]);
      const p = await empty.newPage();
      p.setDefaultTimeout(STEP_MS);
      p.on("pageerror", (e) => problems.push(`uncaught: ${e.message}`));
      await p.goto(`${base}/#home`);
      const panel = p.locator("[data-connect-panel]");
      await panel.waitFor();
      const main = p.locator(".home");
      const inMain = async (name) => main.getByRole("button", { name, exact: true }).count();
      if (await panel.getByRole("button", { name: "New document" }).count()) throw new Error("the panel repeats New document");
      if (await panel.getByRole("button", { name: "Import files" }).count()) throw new Error("the panel repeats Import files");
      if (await inMain("New document") !== 1) throw new Error("New document is not once in the top bar");
      if (await inMain("Import files") !== 1) throw new Error("Import files is not once in the top bar");
      const url = (await panel.locator("[data-cp-url]").textContent())?.trim();
      if (!/\/mcp$/.test(url || "")) throw new Error(`the panel shows no MCP address: ${url}`);
      if (await panel.locator(".cp-steps li").count() < 3) throw new Error("the panel shows no next steps");
      const hrefs = await panel.locator("[data-cp-guide]").evaluateAll((as) => as.map((a) => a.getAttribute("href")));
      if (!hrefs.includes("https://vincs.io/docs/mcp/")) throw new Error(`no MCP guide link: ${hrefs.join(", ")}`);
      await panel.getByRole("button", { name: "Copy address" }).click();
      await p.locator("[data-cp-state]").filter({ hasText: /Address copied|Couldn't copy/ }).waitFor();
      const shots = process.env.VINC_SMOKE_SHOTS && resolve(process.env.VINC_SMOKE_SHOTS);
      if (shots) {
        await mkdir(shots, { recursive: true });
        for (const theme of ["light", "dark"]) {
          await p.evaluate((t) => localStorage.setItem("vinc.theme", t), theme);
          for (const [w, h] of [[1280, 720], [390, 844]]) {
            await p.setViewportSize({ width: w, height: h });
            await p.reload();
            await panel.waitFor();
            await p.waitForFunction((t) => document.documentElement.dataset.theme === t || document.documentElement.classList.contains(t), theme);
            await p.screenshot({ path: join(shots, `empty-connect-${w}x${h}-${theme}.png`) });
          }
        }
      }
    } finally {
      await empty.close();
    }
  });

  await context.tracing.stop();
  context = null;
}

let failed = false;
try {
  await main();
  say(`passed: ${timings.map(([n, ms]) => `${n} ${ms} ms`).join(" · ")}`);
} catch (e) {
  failed = true;
  console.error(e?.reported ? e.message : `smoke setup failed: ${e?.stack || e}`);
  if (problems.length) console.error(`problems seen:\n  ${problems.join("\n  ")}`);
  const tail = sidecarLog.join("").split("\n").slice(-30).join("\n");
  if (tail.trim()) console.error(`sidecar stderr (last lines):\n${tail}`);
} finally {
  await context?.tracing.stop().catch(() => {});
  await browser?.close().catch(() => {});
  await server?.close().catch(() => {});
  if (sidecar && sidecar.exitCode === null) {
    sidecar.kill("SIGTERM");
    await new Promise((r) => { const t = setTimeout(() => { sidecar.kill("SIGKILL"); r(); }, 10_000); sidecar.once("exit", () => { clearTimeout(t); r(); }); });
  }
  const keepOut = failed && out === join(scratch, "output");
  for (const name of keepOut ? ["db", "dist"] : [""])
    await rm(join(scratch, name), { recursive: true, force: true }).catch(() => {});
  say(`${failed ? "FAILED" : "done"} in ${((Date.now() - started) / 1000).toFixed(1)} s`);
  process.exit(failed ? 1 : 0);
}
