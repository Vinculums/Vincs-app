import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';
import { copyBlock } from './ts-load.mjs';

const read = (p) => readFile(new URL(`../${p}`, import.meta.url), 'utf8');
const transpile = (code) => ts.transpileModule(code, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const run = async (code) => (await import(`data:text/javascript;base64,${Buffer.from(transpile(code)).toString('base64')}`)).default;

function slice(src, start, end) {
  const a = src.indexOf(start);
  assert.ok(a >= 0, `missing: ${start}`);
  const b = src.indexOf(end, a + start.length);
  assert.ok(b > a, `missing: ${end}`);
  return src.slice(a, b);
}

const settings = await read('src/surfaces/settings.ts');
const settingsCss = await read('src/css/settings.css');

test('Row 2: Paste-a-key link next to Connect toggles manual key entry, clears email/username, notes MCP key on sign-in, and redraws', async () => {
  const helpers = slice(settings, 'type Row = {', 'function paneHead');
  const head = slice(settings, 'function paneHead(', '\n\nasync function renderSettings');
  const acctFn = slice(settings, 'function renderAccount(', '\n  function renderSpaces(');
  const drawBlock = slice(acctFn, 'const acctBox = body.querySelector<HTMLElement>("#acct-box")', '\n    drawAcct();\n  }');

  const enCopy = await new Function(`return ${await copyBlock('settingsUi', 0)}`)();
  const koCopy = await new Function(`return ${await copyBlock('settingsUi', 1)}`)();
  assert.match(enCopy.syncKeyHint, /MCP key/i);
  assert.match(koCopy.syncKeyHint, /MCP 키/);
  assert.match(koCopy.syncKeyHint, /로그인/);
  assert.equal(enCopy.acctPasteKey, 'Paste a key instead');

  let linked = false;
  let aliveFlag = true;
  let redraws = 0;
  let focused = 0;
  const storageMap = new Map([
    ['vinc.sync.email', 'old@example.com'],
    ['vinc.sync.username', 'olduser'],
  ]);
  const attrs = new Map();
  const listeners = new Map();
  const connectBtn = { addEventListener: (ev, fn) => listeners.set(`connect:${ev}`, fn) };
  const toggleBtn = {
    addEventListener: (ev, fn) => listeners.set(`toggle:${ev}`, fn),
    setAttribute: (k, v) => attrs.set(k, v),
  };
  const keyBox = { hidden: true };
  const keyInput = {
    value: '',
    addEventListener: (ev, fn) => listeners.set(`input:${ev}`, fn),
    focus: () => { focused += 1; },
  };
  const keySave = { addEventListener: (ev, fn) => listeners.set(`save:${ev}`, fn) };
  const keySaid = { textContent: '', hidden: true };
  const resultEl = { textContent: '' };
  const acctBox = {
    innerHTML: '',
    querySelector: (sel) => ({
      '#acct-connect': connectBtn,
      '#acct-result': resultEl,
      '#acct-key-toggle': toggleBtn,
      '#acct-key-box': keyBox,
      '#s-sync-key': keyInput,
      '#s-sync-key-save': keySave,
      '#s-sync-key-said': keySaid,
    })[sel] ?? null,
  };
  const body = { innerHTML: '', querySelector: (sel) => (sel === '#acct-box' ? acctBox : null) };

  let resolveWrite;
  let writeMode = 'ok';
  const writes = [];
  const exec = await run(`
    const esc = (s) => String(s ?? '');
    ${helpers}
    ${head}
    export default (ctx) => {
      const { body, U, hasAccount, accountWho, setAccountKey, connectAccount, localStorage, renderBody, alive } = ctx;
      ${drawBlock}
      drawAcct();
    };
  `);

  exec({
    body,
    U: enCopy,
    hasAccount: () => linked,
    accountWho: () => '',
    setAccountKey: (v) => {
      writes.push(v);
      if (writeMode === 'fail') return Promise.reject(new Error('boom'));
      if (writeMode === 'pending') return new Promise((r) => { resolveWrite = () => { linked = true; r(); }; });
      linked = true;
      return Promise.resolve();
    },
    connectAccount: async () => 'aborted',
    localStorage: {
      removeItem: (k) => storageMap.delete(k),
    },
    renderBody: () => { redraws += 1; },
    alive: () => aliveFlag,
  });

  assert.match(acctBox.innerHTML, /id="acct-connect"[\s\S]*id="acct-key-toggle"/);
  assert.match(acctBox.innerHTML, /id="acct-key-box"[^>]*hidden/);
  assert.match(acctBox.innerHTML, /id="s-sync-key"/);
  assert.match(acctBox.innerHTML, /id="s-sync-key-save"/);
  assert.match(acctBox.innerHTML, /id="s-sync-key-said"/);

  listeners.get('toggle:click')();
  assert.equal(keyBox.hidden, false);
  assert.equal(attrs.get('aria-expanded'), 'true');
  assert.equal(focused, 1);

  listeners.get('toggle:click')();
  assert.equal(keyBox.hidden, true);
  assert.equal(attrs.get('aria-expanded'), 'false');

  listeners.get('toggle:click')();
  writeMode = 'fail';
  keyInput.value = 'vinc_sk_bad';
  await listeners.get('save:click')();
  assert.equal(keySaid.textContent, enCopy.syncKeySaveFailed);
  assert.equal(keySaid.hidden, false);
  assert.equal(keyInput.value, 'vinc_sk_bad');
  assert.equal(storageMap.has('vinc.sync.email'), true);
  assert.equal(storageMap.has('vinc.sync.username'), true);
  assert.equal(redraws, 0);

  writeMode = 'pending';
  keyInput.value = 'vinc_sk_good';
  const firstSave = listeners.get('save:click')();
  await listeners.get('input:change')();
  assert.equal(writes.length, 2);
  resolveWrite();
  await firstSave;
  assert.equal(writes[1], 'vinc_sk_good');
  assert.equal(keyInput.value, '');
  assert.equal(keySaid.textContent, enCopy.syncKeySaved);
  assert.equal(keySaid.hidden, false);
  assert.equal(storageMap.has('vinc.sync.email'), false);
  assert.equal(storageMap.has('vinc.sync.username'), false);
  assert.equal(redraws, 1);

  aliveFlag = false;
  writeMode = 'ok';
  keyInput.value = 'vinc_sk_away';
  await listeners.get('input:keydown')({ key: 'Enter' });
  assert.equal(redraws, 1);
});

test('Row 3: Workspace #s-owner is replaced by Leave sample in renderGeneral shown only when cfg.owner === sample:demo', async () => {
  assert.doesNotMatch(settings, /#?s-owner\b/);
  const helpers = slice(settings, 'type Row = {', 'function paneHead');
  const head = slice(settings, 'function paneHead(', '\n\nasync function renderSettings');
  const generalFn = slice(settings, 'function renderGeneral(', '\n  const THEME_OPTS');
  const enCopy = await new Function(`return ${await copyBlock('settingsUi', 0)}`)();
  const koCopy = await new Function(`return ${await copyBlock('settingsUi', 1)}`)();
  assert.equal(enCopy.sampleLeave, 'Leave sample');
  assert.ok(koCopy.sampleLeave.length > 0);

  const runGeneral = await run(`
    const esc = (s) => String(s ?? '');
    ${helpers}
    ${head}
    export default (ctx) => {
      const { body, cfg, U, location } = ctx;
      ${generalFn}
      renderGeneral(body);
    };
  `);

  function mountWithOwner(initialOwner) {
    const cfg = { lang: 'en', owner: initialOwner };
    let reloads = 0;
    const listeners = new Map();
    const langSel = { addEventListener: (ev, fn) => listeners.set(`lang:${ev}`, fn) };
    const leaveBtn = { addEventListener: (ev, fn) => listeners.set(`leave:${ev}`, fn) };
    const body = {
      innerHTML: '',
      querySelector(sel) {
        if (sel === '#s-lang') return langSel;
        if (sel === '#s-leave-sample' && this.innerHTML.includes('id="s-leave-sample"')) return leaveBtn;
        return null;
      },
    };
    runGeneral({ body, cfg, U: enCopy, location: { reload: () => { reloads += 1; } } });
    return { body, cfg, listeners, reloads: () => reloads };
  }

  const local = mountWithOwner('tenant:local');
  assert.doesNotMatch(local.body.innerHTML, /id="s-leave-sample"/);

  const sample = mountWithOwner('sample:demo');
  assert.match(sample.body.innerHTML, /id="s-leave-sample"/);
  assert.ok(sample.body.innerHTML.includes(enCopy.sampleLeave));
  sample.listeners.get('leave:click')();
  assert.equal(sample.cfg.owner, 'tenant:local');
  assert.equal(sample.reloads(), 1);
});

test('Row 4: Advanced category and renderAdvanced are removed, resolveCat("advanced") maps to "account", obsolete copy is gone, and CSS uses tokens', async () => {
  assert.doesNotMatch(settings, /function renderAdvanced/);
  assert.doesNotMatch(settings, /id:\s*"advanced"/);

  const catBlock = slice(settings, 'type SettingsCat =', '\ntype Live =');
  const resolveCat = await run(`${catBlock}\nexport default resolveCat;`);
  assert.equal(resolveCat('advanced'), 'account');
  assert.equal(resolveCat('ai'), 'apps');
  assert.equal(resolveCat('data'), 'import');
  assert.equal(resolveCat('data', 'share'), 'share');

  const enCopy = await new Function(`return ${await copyBlock('settingsUi', 0)}`)();
  const koCopy = await new Function(`return ${await copyBlock('settingsUi', 1)}`)();
  for (const gone of ['navAdvanced', 'advancedIntro', 'advEngine', 'engine', 'secret', 'secretHint', 'workspace', 'workspaceHint']) {
    assert.equal(gone in enCopy, false, `EN still has ${gone}`);
    assert.equal(gone in koCopy, false, `KO still has ${gone}`);
  }

  assert.match(settingsCss, /\.set-link\b[^}]*font-size:\s*var\(--fs-sm\)/);
  assert.match(settingsCss, /\.set-link\b[^}]*color:\s*hsl\(var\(--link\)\)/);
});
