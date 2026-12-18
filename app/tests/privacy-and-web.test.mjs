import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile, readdir } from 'node:fs/promises';
import ts from 'typescript';
import { tsUrl } from './ts-load.mjs';

const read = (p) => readFile(new URL(`../${p}`, import.meta.url), 'utf8');
const url = (js) => `data:text/javascript;base64,${Buffer.from(js).toString('base64')}`;
const run = async (code) => (await import(url(ts.transpileModule(code,
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText))).default;
function slice(src, start, end) {
  const a = src.indexOf(start);
  assert.ok(a >= 0, `missing: ${start}`);
  const b = src.indexOf(end, a + start.length);
  assert.ok(b > a, `missing: ${end}`);
  return src.slice(a, b);
}
async function sources(dir = 'src') {
  const out = [];
  for (const e of await readdir(new URL(`../${dir}`, import.meta.url), { withFileTypes: true })) {
    const p = `${dir}/${e.name}`;
    if (e.isDirectory()) out.push(...await sources(p));
    else if (/\.(ts|js)$/.test(e.name)) out.push([p, await read(p)]);
  }
  return out;
}

const api = await read('src/api.ts');
const config = await read('src/api-config.ts');
const transport = await read('src/api-transport.ts');
const space = await read('src/api-space.ts');

test('a failed search is logged with status and duration only', async () => {
  const fn = slice(transport, 'async function logSearchFailure', '\n}\n') + '\n}\n';
  const logSearchFailure = await run(`const sent = []; const warned = [];
    const console = { warn: (m) => warned.push(m) };
    async function shellInvoke() { return async (cmd, args) => { sent.push([cmd, args]); }; }
    ${fn}
    export default async (s, d) => { await logSearchFailure(s, d); return { sent, warned }; };`);
  const { sent, warned } = await logSearchFailure(503, 12.4);
  assert.deepEqual(sent, [['plugin:log|log', { level: 4, message: 'GET /api/graph/search failed status=503 duration_ms=12', location: 'search' }]]);
  assert.deepEqual(warned, ['[search] GET /api/graph/search failed status=503 duration_ms=12']);
  const args = [...transport.matchAll(/await logSearchFailure\(([^;]*)\);/g)].map((m) => m[1]);
  assert.ok(args.length >= 3);
  for (const a of args) assert.match(a, /^(0|200|response\.status), performance\.now\(\) - started$/);
});

test('the app sends no usage, crash or analytics data', async () => {
  const files = await sources();
  const offenders = [];
  for (const [p, s] of files) {
    if (/sendBeacon|new WebSocket|XMLHttpRequest|new EventSource|sentry|posthog|gtag\(|mixpanel|amplitude|telemetry/i.test(s.replace(/\/\/.*$|\/\*[\s\S]*?\*\//gm, '')))
      offenders.push(p);
  }
  assert.deepEqual(offenders, []);
  const pkg = JSON.parse(await read('package.json'));
  for (const dep of Object.keys({ ...pkg.dependencies, ...pkg.devDependencies }))
    assert.doesNotMatch(dep, /sentry|posthog|analytics|mixpanel|amplitude|segment|datadog|bugsnag|rollbar/i);
  const cargo = await read('src-tauri/Cargo.toml');
  assert.doesNotMatch(cargo, /sentry|analytics|telemetry|bugsnag|rollbar/i);
});

test('outbound addresses are the graph and the site pages only', async () => {
  const allowed = [/^https:\/\/vincs\.io\/(terms|privacy|connect-app|account|app|download|docs)\//, /^https:\/\/mcp\.vincs\.io\/mcp$/,
    /^http:\/\/127\.0\.0\.1:/, /^http:\/\/tauri\.localhost$/, /^http:\/\/www\.w3\.org\/2000\/svg$/,
    /^https:\/\/modelcontextprotocol\.io\/favicon\.svg$/];
  const found = [];
  for (const [p, s] of await sources()) {
    for (const m of s.matchAll(/https?:\/\/[-\w.:/${}?=&%#]+/g)) {
      const u = m[0].replace(/\$\{.*$/, '').replace(/[`'"]$/, '');
      if (!allowed.some((re) => re.test(u))) found.push(`${p}: ${u}`);
    }
  }
  assert.deepEqual(found, []);
  let fetches = 0;
  for (const [p, s] of await sources()) {
    for (const m of s.matchAll(/\bfetch\((new URL\([^)]*\)|"[^"]*"|[\w.]+)/g)) {
      assert.match(m[1], /^(new URL\("[^"]+", (cfg\.base|location\.origin)\)|new URL\(path, location\.origin\)|"\/api\/[^"]+"|url)$/, `${p}: fetch(${m[1]})`);
      fetches++;
    }
  }
  assert.ok(fetches >= 5);
  const doors = [...(api + space).matchAll(/\bwebFetch\(([^)]*?)[,)]/g)].map((m) => m[1]).filter((a) => !a.startsWith('path: string'));
  assert.ok(doors.length >= 5 && doors.every((a) => /^"\/[^"]+"$/.test(a)), doors.join(' | '));
  assert.match(transport, /const url = new URL\(WEB \? "\/api\/graph" \+ path : path, cfg\.base\);/);
});

test('the web build has no Storage or desktop connections in Settings, keeps the host screen, and Advanced is removed', async () => {
  const settings = await read('src/surfaces/settings.ts');
  const cats = slice(settings, 'const ALL_CATS', '\n  let active');
  const ids = await run(`export default (WEB, REMOTE, SELF = false) => { const U = new Proxy({}, { get: (o, k) => k });
    const COPY = { ui: { tools: { import: "import" } } }; const remote = () => REMOTE; const selfHosted = () => SELF;
    ${cats} return { ids: CATS.map((c) => c.id), groups: GROUPS.map((g) => g.label) }; };`);
  assert.deepEqual(ids(true, true).ids, ['general', 'appearance', 'reading', 'shortcuts',
    'account', 'spaces', 'apps', 'import', 'share', 'graphmd', 'about']);
  assert.deepEqual(ids(true, true).groups, ['groupApp', 'groupAccount', 'groupConnections', 'groupData', 'groupSystem']);
  assert.deepEqual(ids(false, false).ids, ['general', 'appearance', 'reading', 'shortcuts',
    'account', 'spaces', 'storage', 'apps', 'assistants', 'terminal', 'import', 'share', 'graphmd', 'about']);
  assert.deepEqual(ids(false, true).ids, ['general', 'appearance', 'reading', 'shortcuts',
    'account', 'spaces', 'storage', 'apps', 'assistants', 'terminal', 'import', 'share', 'graphmd', 'about']);
  assert.deepEqual(ids(true, true, true).ids, ['general', 'appearance', 'reading', 'shortcuts',
    'account', 'apps', 'import', 'share', 'graphmd', 'about']);
});

test('Share offers Community on the web only', async () => {
  const sheets = await read('src/sheets.ts');
  const dests = slice(sheets, 'const dests: Dest[] = [];', '  dests.push({\n    key: "file"');
  const keys = await run(`export default (WEB, cfg) => { const U = new Proxy({}, { get: (o, k) => k }); ${dests} return dests.map((d) => d.key); };`);
  assert.deepEqual(keys(true, { team: '' }), ['community']);
  assert.deepEqual(keys(true, { team: 't' }), ['personal', 'community']);
  assert.deepEqual(keys(false, { team: '' }), []);
  assert.deepEqual(keys(false, { team: 't' }), ['personal']);
});

test('the web is the hosted origin, not the shell or local dev', async () => {
  const flags = slice(config, 'export const IN_SHELL', '\n\nconst MODE_KEY');
  const decide = await run(`export default (location, SELF_HOSTED_BUILD = false) => { ${flags.replace(/export /g, '').replace(/const DEFAULT_BASE[^\n]*\n/, '')} return { IN_SHELL, WEB }; };`);
  assert.deepEqual(decide({ protocol: 'https:', hostname: 'vincs.io' }), { IN_SHELL: false, WEB: true });
  assert.deepEqual(decide({ protocol: 'tauri:', hostname: 'tauri.localhost' }), { IN_SHELL: true, WEB: false });
  assert.deepEqual(decide({ protocol: 'http:', hostname: 'localhost' }), { IN_SHELL: false, WEB: false });
  assert.deepEqual(decide({ protocol: 'http:', hostname: '127.0.0.1' }), { IN_SHELL: false, WEB: false });
  assert.deepEqual(decide({ protocol: 'http:', hostname: 'localhost' }, true), { IN_SHELL: false, WEB: true });
  assert.deepEqual(decide({ protocol: 'https:', hostname: 'vinc.example.com' }, true), { IN_SHELL: false, WEB: true });
  assert.deepEqual(decide({ protocol: 'tauri:', hostname: 'tauri.localhost' }, true), { IN_SHELL: true, WEB: false });
});

test('the space name is kept next to the space id and never names another space', async () => {
  const store = new Map();
  globalThis.localStorage = { getItem: (k) => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
  globalThis.location = { protocol: 'https:', hostname: 'vincs.io', origin: 'https://vincs.io' };
  const { cfg } = await import(await tsUrl('api-config.ts', {
    './view-session-cache': 'export const viewSessionCache = { clear() {} };',
    './self-hosted': 'export const SELF_HOSTED_BUILD = false;' }));
  cfg.team = 't-1'; cfg.teamName = 'Acme';
  assert.equal(cfg.teamName, 'Acme');
  cfg.team = 't-2';
  assert.equal(cfg.teamName, '', 'another space does not inherit the name');
  cfg.teamName = 'Field'; cfg.team = 't-2';
  assert.equal(cfg.teamName, 'Field', 'setting the same space keeps its name');
  cfg.team = '';
  assert.equal(cfg.teamName, '', 'personal has no stored name');
  cfg.team = 'community:c'; cfg.teamName = 'Physics';
  globalThis.location = { protocol: 'tauri:', hostname: 'tauri.localhost', origin: 'tauri://localhost' };
  const shell = await import(await tsUrl('api-config.ts', {
    './view-session-cache': 'export const viewSessionCache = { clear() {} };',
    './self-hosted': 'export const SELF_HOSTED_BUILD = false;' }));
  shell.dataMode.set('local');
  assert.equal(shell.cfg.team, ''); assert.equal(shell.cfg.teamName, '', 'local mode names no account space');
});

test('the account-cookie routes go through one door: the cookie always, the CSRF mark on writes, JSON when a body is given', async () => {
  const fn = slice(transport, 'function webFetch(', '\n}\n') + '\n}\n';
  const webFetch = await run(`const sent = []; const location = { origin: 'https://vincs.io' };
    const fetch = async (url, init) => { sent.push([String(url), init]); return { ok: true }; };
    const csrfToken = () => 'tok';
    ${fn}
    export default async (...a) => { sent.length = 0; await webFetch(...a); return sent[0]; };`);
  const signal = new AbortController().signal;
  assert.deepEqual(await webFetch('/api/teams'), ['https://vincs.io/api/teams', { credentials: 'include' }]);
  assert.deepEqual(await webFetch('/api/me', {}), ['https://vincs.io/api/me', { credentials: 'include' }]);
  assert.deepEqual(await webFetch('/api/me', { cache: undefined }), ['https://vincs.io/api/me', { credentials: 'include', cache: undefined }]);
  assert.deepEqual(await webFetch('/api/community/agents/destinations', { cache: 'no-store', signal }),
    ['https://vincs.io/api/community/agents/destinations', { credentials: 'include', cache: 'no-store', signal }]);
  assert.deepEqual(await webFetch('/api/selfhost/seats', { method: 'POST', cache: 'no-store', json: { a: 1 } }),
    ['https://vincs.io/api/selfhost/seats', { method: 'POST', credentials: 'include', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'tok' }, body: '{"a":1}' }]);
  assert.deepEqual(await webFetch('/logout', { method: 'POST', cache: 'no-store', json: undefined }),
    ['https://vincs.io/logout', { method: 'POST', credentials: 'include', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'tok' }, body: undefined }]);
  assert.deepEqual(await webFetch('/logout', { method: 'POST' }),
    ['https://vincs.io/logout', { method: 'POST', credentials: 'include', headers: { 'X-CSRF-Token': 'tok' } }]);
});

test('api.ts and its transport send the account cookie only through webFetch and the graph transport', () => {
  assert.equal([...transport.matchAll(/credentials: "include"/g)].length, 2);
  assert.equal([...(api + space).matchAll(/credentials: "include"/g)].length, 0);
  for (const route of ['/api/me', '/api/teams',
    '/api/community/agents/destinations', '/logout', '/api/selfhost/seats'])
    assert.match(api + space, new RegExp(`webFetch\\("${route.replace(/\//g, '\\/')}"`), route);
  assert.doesNotMatch(api + space, /fetch\(new URL\("\/api\/(?!graph)/, 'no raw fetch to an account route');
});
