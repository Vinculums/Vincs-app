import { spawn, spawnSync } from "node:child_process";
import { createHash, createPublicKey, verify } from "node:crypto";
import { closeSync, existsSync, mkdirSync, openSync, readdirSync, readFileSync, readSync, statSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { createServer } from "node:net";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { crc32, deflateSync } from "node:zlib";

const app = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const started = Date.now();
const args = parseArgs(process.argv.slice(2));
const VERSION = args.version || JSON.parse(readFileSync(join(app, "package.json"), "utf8")).version;
const REPO = args.repo || "Vinculums/Vincs-app";
const ASSET = `Vinc_${VERSION}_amd64.AppImage`;
const WORK = resolve(args.work || join(homedir(), ".cache", "vinc-desktop-e2e", new Date().toISOString().replace(/[:.]/g, "-")));
const DL = join(WORK, "download"), APPDIR = join(WORK, "appimage"), HOME = join(WORK, "home");
const RUN = join(WORK, "run"), SHOTS = join(WORK, "shots"), FIX = join(WORK, "fixtures"), LOGS = join(WORK, "logs");
const TAURI_DRIVER = args.driver || join(homedir(), ".cargo", "bin", "tauri-driver");
const NATIVE = args.native || "/usr/bin/WebKitWebDriver";
const XVFB = args.xvfb || "/usr/bin/Xvfb";
const TOTAL_MS = Number(args.timeout || 900) * 1000;
const W3C = "element-6066-11e4-a52e-4f735466cecf";
const DOC = { topic: "qa/desktop", title: "Tide ledger", body: "The keeper logs every tide in the ledger.", edit: "Edited after the first save." };
const SEED = { lighthouse: "concept:qa-lighthouse", role: "concept:agent-qa-keeper", procedure: "concept:procedure-qa-log-tides",
  decision: "decision:qa-tides-are-logged-hourly", decisionTitle: "Tides are logged every hour",
  policy: "decision:policy-qa-no-night-sailing", policyTitle: "No sailing after dark", query: "lighthouse" };

const say = (m) => console.log(`[desktop-e2e ${((Date.now() - started) / 1000).toFixed(1)}s] ${m}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
class Blocked extends Error {}

function parseArgs(list) {
  const out = {};
  for (let i = 0; i < list.length; i++) {
    const m = /^--([a-z-]+)(?:=(.*))?$/.exec(list[i]);
    if (!m) throw new Error(`unknown argument ${list[i]}`);
    out[m[1]] = m[2] !== undefined ? m[2] : (list[i + 1] && !list[i + 1].startsWith("--") ? list[++i] : "1");
  }
  if (out.help) {
    console.log("node app/dev/desktop-e2e.mjs [--version X.Y.Z] [--work DIR] [--appimage FILE] [--driver PATH] [--native PATH] [--timeout SECONDS]");
    process.exit(0);
  }
  return out;
}

const timings = [];
async function phase(name, fn) {
  const t = Date.now();
  say(`${name} ...`);
  try { return await fn(); } finally { timings.push({ phase: name, seconds: +((Date.now() - t) / 1000).toFixed(1) }); }
}

function minisignKey(text) {
  const line = text.split(/\r?\n/).find((l) => l && !l.startsWith("untrusted comment:"));
  const raw = Buffer.from(line.trim(), "base64");
  if (raw.length !== 42 || raw.subarray(0, 2).toString() !== "Ed") throw new Error("not a minisign Ed25519 public key");
  const der = Buffer.concat([Buffer.from("302a300506032b6570032100", "hex"), raw.subarray(10)]);
  return { id: Buffer.from(raw.subarray(2, 10)).reverse().toString("hex").toUpperCase(), key: createPublicKey({ key: der, format: "der", type: "spki" }) };
}

function minisignVerify(pubText, sigText, data) {
  const pub = minisignKey(pubText);
  const lines = sigText.split(/\r?\n/);
  const sig = Buffer.from(lines[1].trim(), "base64");
  const trusted = lines[2] || "";
  const global = Buffer.from((lines[3] || "").trim(), "base64");
  if (sig.length !== 74) throw new Error("malformed minisign signature");
  const alg = sig.subarray(0, 2).toString();
  const keyId = Buffer.from(sig.subarray(2, 10)).reverse().toString("hex").toUpperCase();
  if (keyId !== pub.id) return { ok: false, why: `signed by key ${keyId}, expected ${pub.id}` };
  const msg = alg === "ED" ? createHash("blake2b512").update(data).digest() : data;
  if (!verify(null, msg, pub.key, sig.subarray(10))) return { ok: false, why: "signature does not match the data" };
  if (!trusted.startsWith("trusted comment: ")) return { ok: false, why: "no trusted comment" };
  const comment = trusted.slice("trusted comment: ".length);
  if (!verify(null, Buffer.concat([sig.subarray(10), Buffer.from(comment)]), pub.key, global))
    return { ok: false, why: "trusted comment signature does not match" };
  return { ok: true, key: pub.id, comment };
}

async function download(name) {
  const dest = join(DL, name);
  if (existsSync(dest)) return dest;
  const url = `https://github.com/${REPO}/releases/download/v${VERSION}/${name}`;
  const r = await fetch(url, { redirect: "follow" });
  if (!r.ok) throw new Error(`${url} answered ${r.status}`);
  writeFileSync(dest, Buffer.from(await r.arrayBuffer()));
  return dest;
}

async function fetchAndVerify() {
  mkdirSync(DL, { recursive: true });
  if (args.appimage) writeFileSync(join(DL, ASSET), readFileSync(resolve(args.appimage)));
  const names = [ASSET, "SHA256SUMS", "SHA256SUMS.minisig", "latest.json", "release-signing.pub"];
  for (const n of names) await download(n);
  const image = readFileSync(join(DL, ASSET));
  const sha = createHash("sha256").update(image).digest("hex");
  const sums = readFileSync(join(DL, "SHA256SUMS"), "utf8");
  const listed = sums.split(/\r?\n/).map((l) => l.trim().split(/\s+\*?/)).find(([, f]) => f === ASSET)?.[0];
  const conf = JSON.parse(readFileSync(join(app, "src-tauri", "tauri.conf.json"), "utf8"));
  const anchor = Buffer.from(conf.plugins.updater.pubkey, "base64").toString("utf8");
  const sumsSig = minisignVerify(anchor, readFileSync(join(DL, "SHA256SUMS.minisig"), "utf8"), Buffer.from(sums));
  const latest = JSON.parse(readFileSync(join(DL, "latest.json"), "utf8"));
  const entry = latest.platforms?.["linux-x86_64-appimage"] || latest.platforms?.["linux-x86_64"];
  const upd = entry ? minisignVerify(anchor, Buffer.from(entry.signature, "base64").toString("utf8"), image) : { ok: false, why: "no linux entry in latest.json" };
  const pubSame = minisignKey(readFileSync(join(DL, "release-signing.pub"), "utf8")).id === minisignKey(anchor).id;
  const out = { asset: ASSET, bytes: image.length, sha256: sha, sha256_listed: listed || null, sha256_match: sha === listed,
    sums_signature: sumsSig, updater_signature: upd, latest_version: latest.version, release_key_matches_repo_key: pubSame };
  if (!out.sha256_match || !sumsSig.ok || !upd.ok || latest.version !== VERSION)
    throw new Error(`release check failed: ${JSON.stringify(out)}`);
  return out;
}

function extract() {
  const image = join(DL, ASSET);
  if (existsSync(join(APPDIR, "AppRun"))) return join(APPDIR, "AppRun");
  const fd = openSync(image, "r");
  const head = Buffer.alloc(64);
  readSync(fd, head, 0, 64, 0);
  closeSync(fd);
  const offset = Number(head.readBigUInt64LE(0x28)) + head.readUInt16LE(0x3a) * head.readUInt16LE(0x3c);
  const r = spawnSync("unsquashfs", ["-q", "-n", "-o", String(offset), "-d", APPDIR, image], { stdio: ["ignore", "ignore", "pipe"] });
  if (r.error || r.status !== 0 || !existsSync(join(APPDIR, "AppRun")))
    throw new Error(`unsquashfs failed (${r.error?.message || r.status}): ${String(r.stderr || "").slice(0, 400)}`);
  return join(APPDIR, "AppRun");
}

function writeFixtures() {
  mkdirSync(FIX, { recursive: true });
  const md = join(FIX, "qa-harbour-notes.md");
  writeFileSync(md, "# Harbour notes\n\nThe lighthouse keeper watches the harbour mouth at night.\n");
  const pack = join(FIX, "qa-harbour-graph.json");
  writeFileSync(pack, JSON.stringify({
    nodes: [
      { id: SEED.lighthouse, type: "concept", title: "Lighthouse", domain: "qa/harbour", one_liner: "The light at the harbour mouth." },
      { id: "concept:qa-tide", type: "concept", title: "Tide", domain: "qa/harbour" },
      { id: SEED.role, type: "concept", title: "Agent role: Harbour keeper", domain: "agent",
        props: { tier: "execute", mission: "Keeps the harbour ledger.", procedures: [SEED.procedure] } },
      { id: SEED.procedure, type: "concept", title: "Log the tides", domain: "agent", props: { kind: "procedure", agent: SEED.role } },
      { id: SEED.decision, type: "decision", title: SEED.decisionTitle, domain: "agent" },
      { id: SEED.policy, type: "decision", title: SEED.policyTitle, domain: "agent",
        props: { rule: { disallowed_tools: ["Bash"], capabilities: { deny: ["harbour.sail.night"] } } } },
    ],
    edges: [
      { from: SEED.lighthouse, to: "concept:qa-tide", type: "relates_to" },
      { from: SEED.decision, to: SEED.procedure, type: "about" },
      { from: SEED.decision, to: SEED.role, type: "about" },
      { from: SEED.policy, to: SEED.procedure, type: "about" },
    ],
  }, null, 2));
  return [md, pack];
}

function isolatedEnv(display) {
  for (const d of [HOME, join(HOME, ".config"), join(HOME, ".local", "share"), join(HOME, ".cache"), join(HOME, ".local", "state"), join(HOME, "Documents")])
    mkdirSync(d, { recursive: true });
  mkdirSync(RUN, { recursive: true, mode: 0o700 });
  return {
    PATH: "/usr/local/bin:/usr/bin:/bin", LANG: "C.UTF-8", HOME, USER: process.env.USER || "qa",
    XDG_CONFIG_HOME: join(HOME, ".config"), XDG_DATA_HOME: join(HOME, ".local", "share"), XDG_CACHE_HOME: join(HOME, ".cache"),
    XDG_STATE_HOME: join(HOME, ".local", "state"), XDG_RUNTIME_DIR: RUN,
    DBUS_SESSION_BUS_ADDRESS: `unix:path=${join(RUN, "no-session-bus")}`, NO_AT_BRIDGE: "1",
    DISPLAY: display, GDK_BACKEND: "x11", LIBGL_ALWAYS_SOFTWARE: "1", WEBKIT_DISABLE_COMPOSITING_MODE: "1",
  };
}

const procs = [];
function startXvfb() {
  mkdirSync(join(RUN, "fb"), { recursive: true, mode: 0o700 });
  return new Promise((ok, fail) => {
    const p = spawn(XVFB, ["-displayfd", "3", "-screen", "0", "1440x900x24", "-fbdir", join(RUN, "fb"), "-nolisten", "tcp"],
      { stdio: ["ignore", "ignore", "pipe", "pipe"] });
    procs.push(p);
    let buf = "";
    const t = setTimeout(() => fail(new Error("Xvfb gave no display within 15 s")), 15_000);
    p.stdio[3].setEncoding("utf8").on("data", (d) => { buf += d; if (buf.includes("\n")) { clearTimeout(t); ok(`:${buf.trim()}`); } });
    p.on("exit", (c) => { clearTimeout(t); fail(new Error(`Xvfb exited with ${c}`)); });
  });
}

function freePort() {
  return new Promise((ok, fail) => {
    const s = createServer();
    s.listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => ok(port)); });
    s.on("error", fail);
  });
}

let BASE = "", driver = null;
const driverLog = [];
async function startDriver(env) {
  const port = await freePort(), nativePort = await freePort();
  driver = spawn(TAURI_DRIVER, ["--port", String(port), "--native-port", String(nativePort), "--native-driver", NATIVE],
    { env, stdio: ["ignore", "pipe", "pipe"] });
  procs.push(driver);
  for (const s of [driver.stdout, driver.stderr]) s.setEncoding("utf8").on("data", (d) => driverLog.push(d));
  BASE = `http://127.0.0.1:${port}`;
  for (let i = 0; i < 100; i++) {
    if (driver.exitCode !== null) throw new Error(`tauri-driver exited with ${driver.exitCode}: ${driverLog.join("").slice(-600)}`);
    try { const r = await fetch(`${BASE}/status`); if (r.ok) return; } catch {}
    await sleep(150);
  }
  throw new Error("tauri-driver did not answer /status within 15 s");
}

async function wd(method, path, body, ms = 60_000) {
  const r = await fetch(BASE + path, { method, headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(ms) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(`${method} ${path}: ${j.value?.error || r.status} ${String(j.value?.message || "").slice(0, 300)}`);
  return j.value;
}

let S = "";
async function newSession(application) {
  const v = await wd("POST", "/session", { capabilities: { alwaysMatch: { "tauri:options": { application } } } });
  S = `/session/${v.sessionId}`;
}
const exec = (script, a = []) => wd("POST", `${S}/execute/sync`, { script, args: a });
const execAsync = (script, a = []) => wd("POST", `${S}/execute/async`, { script, args: a });
const find = async (css) => (await wd("POST", `${S}/element`, { using: "css selector", value: css }))[W3C];
const click = async (css) => wd("POST", `${S}/element/${await find(css)}/click`, {});
async function pointerClick(css) {
  const el = await find(css);
  await wd("POST", `${S}/actions`, { actions: [{ type: "pointer", id: "mouse", parameters: { pointerType: "mouse" }, actions: [
    { type: "pointerMove", duration: 0, origin: { [W3C]: el }, x: 0, y: 0 }, { type: "pointerDown", button: 0 }, { type: "pointerUp", button: 0 }] }] });
  await wd("DELETE", `${S}/actions`).catch(() => {});
}
async function clickAny(css) {
  const tried = [];
  for (const [how, fn] of [["element click", () => click(css)], ["element click on its ring", () => click(`${css} circle`)],
    ["pointer click", () => pointerClick(css)], ["pointer click on its ring", () => pointerClick(`${css} circle`)]]) {
    try { await fn(); return tried.length ? `${how} (refused before: ${tried.join("; ")})` : how; } catch (e) { tried.push(`${how}: ${e.message.replace(/^\S+ \S+: /, "").slice(0, 60)}`); }
  }
  await exec("document.querySelector(arguments[0]).dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,view:window}));return true", [css]);
  return `a script-dispatched click (WebDriver refused: ${tried.join("; ")})`;
}
const typeInto = async (css, text) => wd("POST", `${S}/element/${await find(css)}/value`, { text });
const textOf = (css) => exec("const e=document.querySelector(arguments[0]);return e?e.textContent.trim():null", [css]);
const K = { ctrl: "", shift: "", enter: "", esc: "", end: "" };

async function keys(...chords) {
  const actions = [];
  for (const chord of chords) {
    const parts = Array.isArray(chord) ? chord : [...chord];
    for (const k of parts) actions.push({ type: "keyDown", value: k });
    for (const k of [...parts].reverse()) actions.push({ type: "keyUp", value: k });
  }
  await wd("POST", `${S}/actions`, { actions: [{ type: "key", id: "kb", actions }] });
  await wd("DELETE", `${S}/actions`).catch(() => {});
}

async function waitFor(pred, ms, what) {
  const until = Date.now() + ms;
  let last = null;
  while (Date.now() < until) {
    try { last = await exec(`return (function(){${pred}})()`); if (last) return last; } catch (e) { last = e.message; }
    await sleep(250);
  }
  throw new Error(`timed out after ${ms / 1000}s waiting for ${what}${last ? ` (last: ${String(last).slice(0, 160)})` : ""}`);
}
const waitCss = (css, ms, what) => waitFor(`return !!document.querySelector(${JSON.stringify(css)})`, ms, what || css);

const HOOK = `if(!window.__qa){window.__qa=[];const p=(m)=>window.__qa.push(String(m).slice(0,400));
addEventListener('error',(e)=>p('error: '+(e.message||(e.target&&e.target.src)||e.type)+(e.filename?' at '+e.filename+':'+e.lineno:'')),true);
addEventListener('unhandledrejection',(e)=>p('unhandled rejection: '+((e.reason&&(e.reason.message||e.reason.stack))||e.reason)));
const ce=console.error.bind(console);console.error=(...a)=>{p('console.error: '+a.map((x)=>x&&x.message?x.message:typeof x==='object'?JSON.stringify(x):String(x)).join(' '));ce(...a)};}
return true`;
const hook = () => exec(HOOK).catch(() => false);
const drainErrors = () => exec("const x=window.__qa||[];window.__qa=[];return x").catch(() => []);

function appLog() {
  const f = join(HOME, ".local", "share", "app.vinc.desktop", "logs", "vinc.log");
  return existsSync(f) ? readFileSync(f, "utf8") : "";
}

async function dismissToast() {
  await exec("const b=document.querySelector('.update-toast [data-act=\"later\"]');if(b){b.click();return true}return false").catch(() => false);
}

function pngOf(w, h, rgb) {
  const raw = Buffer.alloc((w * 3 + 1) * h);
  for (let y = 0; y < h; y++) rgb.copy(raw, y * (w * 3 + 1) + 1, y * w * 3, (y + 1) * w * 3);
  const chunk = (t, d) => {
    const td = Buffer.concat([Buffer.from(t), d]), len = Buffer.alloc(4), crc = Buffer.alloc(4);
    len.writeUInt32BE(d.length);
    crc.writeUInt32BE(crc32(td));
    return Buffer.concat([len, td, crc]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from("89504e470d0a1a0a", "hex"), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}

function framebufferPng() {
  const b = readFileSync(join(RUN, "fb", "Xvfb_screen0"));
  const H = (i) => b.readUInt32BE(i * 4);
  const [size, w, h, order, bpp, bpl, ncolors] = [H(0), H(4), H(5), H(7), H(11), H(12), H(19)];
  if (bpp !== 32) throw new Error(`framebuffer has ${bpp} bits per pixel`);
  const base = size + ncolors * 12, rgb = Buffer.alloc(w * h * 3);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const p = base + y * bpl + x * 4, v = order === 0 ? b.readUInt32LE(p) : b.readUInt32BE(p), i = (y * w + x) * 3;
    rgb[i] = (v >> 16) & 255; rgb[i + 1] = (v >> 8) & 255; rgb[i + 2] = v & 255;
  }
  return pngOf(w, h, rgb);
}

async function shot(name) {
  mkdirSync(SHOTS, { recursive: true });
  const f = join(SHOTS, `${name}.png`);
  try { writeFileSync(f, Buffer.from(await wd("GET", `${S}/screenshot`, undefined, 10_000), "base64")); return f; } catch (e) {
    const g = join(SHOTS, `${name}.x11.png`);
    try { writeFileSync(g, framebufferPng()); return `${g} (WebDriver screenshot failed: ${e.message.slice(0, 60)}; this is the X display)`; }
    catch (x) { return `none (${e.message.slice(0, 80)}; ${x.message.slice(0, 80)})`; }
  }
}

const results = [];
async function step(id, name, body) {
  const t = Date.now(), logBefore = appLog().length;
  const rec = { id, name, status: "pass", detail: "", screenshots: [], page_errors: [], log_errors: [], seconds: 0 };
  say(`step ${id} ${name}`);
  await hook();
  await dismissToast();
  const snap = async (suffix) => { rec.screenshots.push(await shot(`${id}${suffix ? `-${suffix}` : ""}`)); };
  try {
    rec.detail = (await body(snap)) || "";
  } catch (e) {
    rec.status = e instanceof Blocked ? "blocked" : "fail";
    rec.detail = e.message;
    if (!(e instanceof Blocked)) rec.page_state = await exec("const s=document.getElementById('surface');return {hash:location.hash,signin:!!document.getElementById('signin-screen'),text:s?s.innerText.replace(/\\s+/g,' ').slice(0,400):null}").catch((x) => x.message);
  }
  if (!rec.screenshots.length || rec.status !== "pass") await snap(rec.status === "pass" ? "" : rec.status);
  rec.page_errors = await drainErrors();
  rec.log_errors = appLog().slice(logBefore).split("\n").filter((l) => /\b(ERROR|WARN)\b/.test(l)).map((l) => l.slice(0, 300)).slice(0, 20);
  rec.seconds = +((Date.now() - t) / 1000).toFixed(1);
  results.push(rec);
  say(`  ${rec.status}: ${rec.detail}`);
  return rec.status === "pass";
}

const READY = `const s=document.getElementById('shell');return !document.getElementById('signin-screen')&&s&&!s.inert&&!!document.querySelector('#surface .home')`;

function descendants(root) {
  const kids = new Map();
  for (const d of readdirSync("/proc")) {
    if (!/^\d+$/.test(d)) continue;
    try {
      const stat = readFileSync(`/proc/${d}/stat`, "utf8");
      const ppid = Number(stat.slice(stat.lastIndexOf(")") + 2).split(" ")[1]);
      if (!kids.has(ppid)) kids.set(ppid, []);
      kids.get(ppid).push(Number(d));
    } catch {}
  }
  const out = [], todo = [root];
  while (todo.length) for (const k of kids.get(todo.pop()) || []) { out.push(k); todo.push(k); }
  return out;
}
const comm = (pid) => { try { return readFileSync(`/proc/${pid}/comm`, "utf8").trim(); } catch { return ""; } };
const appProcs = () => (driver ? descendants(driver.pid) : []).filter((p) => !/^WebKitWebDriv/.test(comm(p)) && comm(p) !== "");

async function waitAppGone(ms) {
  const until = Date.now() + ms;
  while (Date.now() < until) { if (!appProcs().length) return true; await sleep(250); }
  return false;
}

function killTree(pid) {
  for (const p of [...descendants(pid)].reverse()) { try { process.kill(p, "SIGTERM"); } catch {} }
  try { process.kill(pid, "SIGTERM"); } catch {}
}

async function cleanup() {
  if (S) await wd("DELETE", S).catch(() => {});
  for (const p of [...procs].reverse()) if (p.exitCode === null) killTree(p.pid);
  await sleep(500);
  for (const p of [...procs].reverse()) if (p.exitCode === null) for (const q of [p.pid, ...descendants(p.pid)]) { try { process.kill(q, "SIGKILL"); } catch {} }
}

async function walk(application, files) {
  let docId = "";
  await step("01-window", "window opens", async (snap) => {
    await waitFor("return document.readyState==='complete'&&!!(document.getElementById('signin-screen')||document.querySelector('#surface .home'))", 60_000, "first screen");
    const rect = await wd("GET", `${S}/window/rect`);
    const title = await wd("GET", `${S}/title`);
    const shell = await exec("return {protocol:location.protocol,host:location.host,skin:document.documentElement.dataset.skin||'',shell:document.documentElement.hasAttribute('data-shell')}");
    await snap();
    if (!(shell.protocol === "tauri:" || shell.host === "tauri.localhost")) throw new Error(`not the Tauri shell origin: ${JSON.stringify(shell)}`);
    await hook();
    await exec("setTimeout(()=>{throw new Error('qa-error-hook-probe')},0);Promise.reject(new Error('qa-rejection-probe'));return true");
    await sleep(300);
    const probe = await drainErrors();
    if (!probe.some((m) => m.includes("qa-error-hook-probe")) || !probe.some((m) => m.includes("qa-rejection-probe")))
      throw new Error(`the page error hook did not record its own probe errors: ${JSON.stringify(probe)}`);
    return `page error hook checked; title "${title}", window ${rect.width}x${rect.height}, origin ${shell.protocol}//${shell.host}, skin ${shell.skin || "unset"}`;
  });

  await step("02-onboarding", "first-launch onboarding: choose this device", async (snap) => {
    const first = await exec("const s=document.getElementById('signin-screen');return s?{title:(document.getElementById('signin-title')||{}).textContent||'',buttons:[...s.querySelectorAll('button')].map((b)=>b.id)}:null");
    if (!first) throw new Error("a fresh install opened without the first screen");
    if (!first.buttons.includes("fr-local")) throw new Error(`the first screen has no this-device choice: ${first.buttons.join(", ")}`);
    await snap("first-screen");
    await click("#fr-local");
    await waitFor(READY, 60_000, "documents home after choosing this device");
    const conf = JSON.parse(readFileSync(join(HOME, ".vinc", "config.json"), "utf8"));
    if (conf.mode !== "local" || conf.mode_chosen !== true) throw new Error(`config after the choice: ${JSON.stringify(conf)}`);
    await waitCss("#tb-space #tb-signin", 10_000, "the Sign in control in the top bar");
    const label = await textOf("#tb-signin");
    await snap("home");
    return `"${first.title}" offered ${first.buttons.join(", ")}; this device wrote ${JSON.stringify(conf)}; top bar shows "${label}"`;
  });

  await step("03-document", "create a document and edit it", async (snap) => {
    await exec("location.hash='#home';return true");
    await waitCss('#surface .home button[data-act="new"]', 20_000, "New document button");
    await click('#surface .home button[data-act="new"]');
    await waitCss("#wr-topic", 15_000, "the writer");
    await typeInto("#wr-topic", DOC.topic);
    await waitCss(".cm-content", 15_000, "the CodeMirror body");
    await click(".cm-content");
    await keys([K.ctrl, K.end], ...DOC.title, K.enter, ...DOC.body);
    await keys([K.ctrl, "s"]);
    await waitFor("return /^#home\\/doc\\//.test(location.hash)&&location.hash", 30_000, "the first save");
    docId = decodeURIComponent((await exec("return location.hash")).replace(/^#home\/doc\//, ""));
    await snap("saved");
    await waitCss(".cm-content", 15_000, "the reopened editor");
    await click(".cm-content");
    await keys([K.ctrl, K.end], K.enter, ...DOC.edit);
    await keys([K.ctrl, "s"]);
    await waitFor(`const s=document.getElementById('ed-status');return s&&/saved|indexing/i.test(s.textContent)&&!/unsaved/i.test(s.textContent)&&s.textContent`, 30_000, "the edit save");
    await exec("location.hash='#home';return true");
    await waitCss("#surface .home", 15_000, "home");
    await exec(`location.hash=${JSON.stringify(`#home/doc/${docId}`)};return true`);
    const body = await waitFor(`const c=document.querySelector('.cm-content');return c&&c.textContent.includes(${JSON.stringify(DOC.edit)})&&c.textContent`, 20_000, "the edit after reopening");
    await snap("reopened");
    return `saved as ${docId}; after reopening, the body reads "${body.slice(0, 90)}"`;
  });

  await step("04-intake", "put a file in", async (snap) => {
    await exec("location.hash='#home';return true");
    await waitCss('#surface .home button[data-act="import"]', 20_000, "Import files button");
    await click('#surface .home button[data-act="import"]');
    await waitCss("#file-input", 20_000, "the import file input");
    await snap("sheet");
    await exec("const i=document.getElementById('file-input');i.hidden=false;i.style.display='block';return true");
    await typeInto("#file-input", files.join("\n"));
    const done = await waitFor("const s=document.querySelector('.success-stage');const e=document.querySelector('.error-banner');return (s&&('ok: '+(s.querySelector('h2')||s).textContent.trim()))||(e&&('err: '+e.textContent.trim()))", 60_000, "the import result");
    await snap("result");
    await keys(K.esc);
    if (done.startsWith("err: ")) throw new Error(`import failed: ${done.slice(5, 300)}`);
    return `${files.length} files (markdown and a JSON fragment): ${done.slice(4, 200)}`;
  });

  await step("05-graph", "graph view and open a node", async (snap) => {
    await exec("document.querySelector('.sheet-scrim .sheet-x')?.click();location.hash='#view';return true");
    await waitCss("svg#cmp-g g.node", 30_000, "graph nodes");
    const count = await exec("return document.querySelectorAll('svg#cmp-g g.node').length");
    await snap("map");
    const DETAIL = "const p=document.getElementById('docpane');const d=document.getElementById('view-detail');return document.getElementById('shell').dataset.doc==='open'&&p&&!p.hidden&&d&&!d.hidden&&d.innerText.replace(/\\s+/g,' ').trim().slice(0,200)";
    const node = `svg#cmp-g g.node[data-id^="${SEED.lighthouse}"]`;
    const path = [];
    for (let i = 0; i < 6 && !(await exec(`return !!document.querySelector(${JSON.stringify(node)})`)); i++) {
      const hub = await exec(`const n=[...document.querySelectorAll('svg#cmp-g g.node:not(.sel)')];const l=(g)=>(g.getAttribute('aria-label')||'').trim();const pick=n.find((g)=>/ harbour$/.test(l(g)))||n.find((g)=>/ qa$/.test(l(g)));return pick?pick.dataset.id:null`);
      if (!hub) break;
      path.push(hub.split("@@")[0]);
      await clickAny(`svg#cmp-g g.node[data-id="${hub}"]`);
      await sleep(700);
    }
    if (!(await exec(`return !!document.querySelector(${JSON.stringify(node)})`))) throw new Error(`walked ${path.join(" > ") || "nothing"} but the Lighthouse node is not on the map`);
    const how = await clickAny(node);
    await sleep(500);
    if (!(await exec(DETAIL))) await clickAny(`${node}.sel`);
    const detail = await waitFor(DETAIL, 20_000, "the node detail");
    await snap("detail");
    if (!/Lighthouse/.test(detail)) throw new Error(`the detail opened but shows "${detail}"`);
    return `${count} marks on the first map; walked ${path.join(" > ")}; opened the Lighthouse node by ${how} (detail: "${detail.slice(0, 80)}"); hash ${decodeURIComponent(await exec("return location.hash"))}`;
  });

  await step("05b-graph-root", "graph view: the All topics hub opens no topic details", async (snap) => {
    const HUB = 'svg#cmp-g g.node[data-role="hub"].sel';
    await exec("document.getElementById('docpane-close')?.click();location.hash='#home';return true");
    await waitCss("#surface .home", 15_000, "home");
    await exec("location.hash='#view';return true");
    await waitCss(HUB, 30_000, "the focused root hub");
    const root = await exec("const g=document.querySelector(arguments[0]);return {id:g.dataset.id,label:g.getAttribute('aria-label')}", [HUB]);
    if (root.id !== "topic:") {
      await clickAny(HUB);
      const detail = await waitFor("const d=document.getElementById('view-detail');const t=d&&d.innerText.replace(/\\s+/g,' ').trim();return document.getElementById('shell').dataset.doc==='open'&&!d.hidden&&t&&!/Loading/i.test(t)&&t.slice(0,200)", 20_000, "the hub detail to finish loading");
      await snap();
      if (/unavailable|don.t have access/i.test(detail)) throw new Error(`clicking the focused root hub (${root.label}, data-id "${root.id}") opens a detail that reads "${detail}"`);
      return `the graph has one top level topic, so its hub ${root.label} is the root and opened: "${detail.slice(0, 120)}"`;
    }
    const before = await exec("return decodeURIComponent(location.hash)");
    const how = await clickAny(HUB);
    const focused = await exec("const g=document.querySelector(arguments[0]);g.focus();return document.activeElement===g", [HUB]);
    if (!focused) throw new Error(`the root hub ${root.label} does not take keyboard focus`);
    await keys(K.enter);
    await sleep(1_500);
    await snap();
    const st = await exec("const d=document.getElementById('view-detail');return {open:document.getElementById('shell').dataset.doc==='open'&&!!d&&!d.hidden,text:d?d.innerText.replace(/\\s+/g,' ').trim().slice(0,200):'',hash:decodeURIComponent(location.hash),centre:document.querySelector(arguments[0])?.dataset.id??null}", [HUB]);
    if (st.open) throw new Error(`pressing the root hub ${root.label} opened a detail panel that reads "${st.text}"`);
    if (/domain:/.test(st.hash)) throw new Error(`pressing the root hub ${root.label} set the hash ${st.hash}`);
    if (st.centre !== "topic:") throw new Error(`pressing the root hub ${root.label} moved the centre to ${st.centre}`);
    return `root hub ${root.label}: ${how} and Enter opened no detail panel; the hash stayed ${st.hash || before} and the hub stayed in the centre`;
  });

  await step("06-search", "search with Ctrl K", async (snap) => {
    await exec("document.getElementById('docpane-close')?.click();location.hash='#home';return true");
    await waitCss("#surface .home", 15_000, "home");
    await click("#surface .home h1").catch(() => {});
    await keys([K.ctrl, "k"]);
    const focused = await waitFor("return document.activeElement&&document.activeElement.id==='tb-q'", 5_000, "Ctrl K to focus the search box");
    await keys(...SEED.query);
    const rows = await waitFor("const r=[...document.querySelectorAll('#tb-results button.tb-row')];return r.length&&r.map((b)=>(b.querySelector('.tb-rtitle')||b).textContent.trim())", 20_000, "search results");
    await snap("results");
    await exec("window.__qaHash=[location.hash];window.__qaHashOn||addEventListener('hashchange',()=>window.__qaHash&&window.__qaHash.push(location.hash));window.__qaHashOn=true;return true");
    await keys(K.enter);
    let hash;
    try { hash = await waitFor("return /^#(home\\/doc|view\\/trace)\\//.test(location.hash)&&location.hash", 15_000, "Enter to open the first result"); }
    catch (e) {
      const seen = await exec("return (window.__qaHash||[]).map(decodeURIComponent)");
      const sel = await exec("const g=document.querySelector('svg#cmp-g g.node.sel');return g?g.getAttribute('aria-label'):null");
      throw new Error(`${e.message}; the hash went ${seen.join(" > ")}; the map's focused node is ${sel}`);
    }
    await snap("opened");
    return `Ctrl K focused #tb-q (${focused}); "${SEED.query}" gave ${rows.length} rows (${rows.slice(0, 4).join(" | ")}); Enter opened ${decodeURIComponent(hash)}`;
  });

  await step("07-agents", "agent view with its decisions", async (snap) => {
    await exec("location.hash='#home';return true");
    await waitCss('#lnb-agents-row', 15_000, "the Agent rail button");
    await click('#lnb-agents-row');
    await waitCss(".agents-board", 20_000, "the agents board");
    const pols = await waitFor("const l=document.querySelector('.agent-map section.am-policies .am-pol-list');return l&&[l.innerText,...[...l.querySelectorAll('input,textarea')].map((i)=>i.value)].join(' ').replace(/\\s+/g,' ').trim()", 30_000, "the policies on the agent map");
    await sleep(1500);
    const decs = await exec("return [...document.querySelectorAll('section.am-decisions li.am-dec .am-dec-title')].map((a)=>a.textContent.trim()).filter(Boolean).join(' | ')");
    const marks = await exec("return document.querySelectorAll('.agent-map svg.am-svg [data-pick]').length");
    await snap();
    if (!pols.includes(SEED.policyTitle)) throw new Error(`the policies section reads "${pols.slice(0, 160)}" and lacks the policy "${SEED.policyTitle}"`);
    const ordinary = decs.includes(SEED.decisionTitle) ? `the decision "${SEED.decisionTitle}" is listed under Decisions`
      : `the ordinary decision "${SEED.decisionTitle}" is not listed: this build has no Decisions section on the agent map`;
    return `agent map drawn (${marks} picks); the policy "${SEED.policyTitle}" is listed under Policies; ${ordinary}`;
  });

  await step("08-settings", "settings and the theme toggle", async (snap) => {
    await exec("location.hash='#home';return true");
    await waitCss("#rail-settings", 15_000, "the Settings button");
    await click("#rail-settings");
    await waitCss('.sheet[role="dialog"] button.settings-cat[data-cat="appearance"]', 15_000, "the Settings sheet");
    await snap("sheet");
    await click('button.settings-cat[data-cat="appearance"]');
    await waitCss('button[data-theme-opt="light"]', 10_000, "the theme options");
    await click('button[data-theme-opt="light"]');
    await waitFor("return document.documentElement.dataset.theme==='light'", 5_000, "html[data-theme=light]");
    await snap("light");
    await click('button[data-theme-opt="dark"]');
    await waitFor("return document.documentElement.dataset.theme==='dark'", 5_000, "html[data-theme=dark]");
    await snap("dark");
    await click('button[data-theme-opt="light"]');
    await waitFor("return document.documentElement.dataset.theme==='light'", 5_000, "html[data-theme=light] again");
    const stored = await exec("return localStorage.getItem('vinc.theme')");
    await keys(K.esc);
    return `light and dark both applied to html[data-theme]; left on light (stored vinc.theme=${stored}) to check it survives the relaunch`;
  });

  await step("09-relaunch", "quit and relaunch with the data kept", async (snap) => {
    const before = appProcs().length;
    await exec("setTimeout(()=>document.getElementById('tb-close').click(),50);return true");
    const gone = await waitAppGone(30_000);
    await wd("DELETE", S).catch(() => {});
    S = "";
    const left = appProcs();
    if (!gone) left.forEach((p) => { try { process.kill(p, "SIGTERM"); } catch {} });
    const sessionFileLeft = existsSync(join(HOME, ".vinc", "session.json"));
    await waitAppGone(10_000);
    await newSession(application);
    await hook();
    await waitFor(READY, 60_000, "the first screen after relaunch");
    const restored = await exec("return location.hash");
    await click('#tb-to-docs').catch(() => {});
    await exec("location.hash='#home';return true");
    await waitCss("#surface .home:not(.agents) .home-head", 20_000, "documents home after relaunch");
    const state = await waitFor(`const rows=[...document.querySelectorAll('#surface .home a.home-row .home-rtitle, #lnb-body .lnb-doc')].map((r)=>r.textContent.trim());
      return rows.some((t)=>t.includes(${JSON.stringify(DOC.title)}))&&{rows:[...new Set(rows)],theme:document.documentElement.dataset.theme}`, 30_000, "the saved document in the list");
    await snap();
    if (!gone) throw new Error(`the close button left ${left.length} of ${before} app processes running after 30 s (${left.map(comm).join(", ")})`);
    if (sessionFileLeft) throw new Error("~/.vinc/session.json was left behind after quitting");
    if (state.theme !== "light") throw new Error(`theme after relaunch is ${state.theme}, expected light`);
    if (!state.rows.some((t) => /harbour/i.test(t))) throw new Error(`imported document missing after relaunch: ${state.rows.join(" | ")}`);
    return `the app exited on Close and relaunched without the sign-in screen at ${restored || "#"}; documents kept (${state.rows.join(" | ")}); theme kept (${state.theme})`;
  });
}

function table() {
  const rows = results.map((r) => `| ${r.id} | ${r.name} | ${r.status} | ${r.seconds}s | ${r.screenshots.join("<br>")} | ${String(r.detail).replace(/\|/g, "\\|").replace(/\n/g, " ")} | ${r.page_errors.length + r.log_errors.length} |`);
  return ["| Step | What | Result | Time | Screenshots | Detail | Errors |", "|---|---|---|---|---|---|---|", ...rows].join("\n");
}

async function main() {
  mkdirSync(LOGS, { recursive: true });
  const guard = setTimeout(async () => { say(`run exceeded ${TOTAL_MS / 1000}s; stopping`); await cleanup(); process.exit(3); }, TOTAL_MS);
  const report = { version: VERSION, work: WORK, started: new Date(started).toISOString() };
  try {
    for (const tool of [TAURI_DRIVER, NATIVE, XVFB]) if (!existsSync(tool)) throw new Error(`missing ${tool}`);
    report.release = await phase("download and verify", fetchAndVerify);
    const application = await phase("extract", async () => extract());
    const files = writeFixtures();
    const display = await phase("start Xvfb", startXvfb);
    const env = isolatedEnv(display);
    await phase("start tauri-driver", () => startDriver(env));
    await phase("first launch", () => newSession(application));
    await phase("walk the screens", () => walk(application, files));
  } catch (e) {
    report.error = e.message;
    say(`stopped: ${e.message}`);
  } finally {
    clearTimeout(guard);
    await cleanup();
  }
  report.steps = results;
  report.timings = timings;
  report.seconds = +((Date.now() - started) / 1000).toFixed(1);
  writeFileSync(join(LOGS, "tauri-driver.log"), driverLog.join(""));
  writeFileSync(join(LOGS, "vinc.log"), appLog());
  writeFileSync(join(WORK, "report.json"), JSON.stringify(report, null, 2));
  writeFileSync(join(WORK, "report.md"), `${table()}\n\nTotal ${report.seconds}s. ${timings.map((t) => `${t.phase} ${t.seconds}s`).join(", ")}\n`);
  console.log(`\n${table()}\n`);
  say(`report ${join(WORK, "report.json")}; total ${report.seconds}s`);
  const failed = results.filter((r) => r.status === "fail").length;
  process.exit(report.error ? 2 : failed ? 1 : 0);
}

await main();
