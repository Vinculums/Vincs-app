import { accountMode, api, buildId, cfg, chooseThisDevice, forgetMemberKey, messageOf, remote, selfHostedSeats, selfHostedSignOut, WEB, shellInvoke } from "../api";
import { mcpUrl, selfHosted } from "../self-hosted";
import { spaceMcpAddress } from "../connect-address";
import { chooseTheme, storedTheme } from "../theme-apply";
import { accountKey, accountWho, connectAccount, forgetAccount, hasAccount, keyIsOnDisk, openBrowser,
         mcpKeyPresent,
         setAccountKey } from "../account-connect";
import { COPY } from "../copy";
import { esc, openSheet, type SheetHandle } from "../components";
import { loadPrefs, savePrefs, shellRailW, RAIL_MIN, RAIL_MAX } from "../view-prefs";
import { DOC_CHOICES, DOC_DEFAULTS, currentDocPrefs, setDocPrefs, type DocPrefs } from "../doc-options";
import { disposeEditorsIn } from "../doc-editor";
import { mountStorage } from "../storage-mode";
import { mountTopicConversion } from "../topic-conversion";
import { mountAddTemplate } from "../job-templates";
import { notifyLine, readNotifyStatus, teamNotifyPage } from "../team-notify";
import { call } from "../api-transport";
import { mountHostScreen } from "../hosts";
import { autoSyncOn, failLines, listHosts, pickHostFolder, setAutoSync, syncState, turnHostOff } from "../role-sync";
import { shortcutList } from "../shortcuts";

type SettingsCat =
  | "general" | "appearance" | "reading" | "shortcuts"
  | "account" | "spaces" | "storage"
  | "apps" | "assistants" | "terminal"
  | "import" | "share" | "graphmd"
  | "about";
type LegacyCat = "ai" | "data" | "advanced";
type DataTab = "import" | "share";

function resolveCat(cat: SettingsCat | LegacyCat, tab?: DataTab): SettingsCat {
  if (cat === "data") return tab ?? "import";
  if (cat === "ai") return "apps";
  if (cat === "advanced") return "account";
  return cat;
}

type Live = {
  go: (cat: SettingsCat | LegacyCat, dataTab?: DataTab) => void;
  close: () => void;
};
let live: Live | null = null;

export function openSettings(start: SettingsCat | LegacyCat = "general", dataTab?: DataTab, toggle = false) {
  if (live) {
    if (toggle) { live.close(); return; }
    live.go(start, dataTab);
    return;
  }
  const sheet: SheetHandle = openSheet({
    title: COPY.ui.topbar.settings,
    size: "panel",
    onClose: () => { live = null; disposeEditorsIn(sheet.el); },
  });
  let queued: { cat: SettingsCat | LegacyCat; tab?: DataTab } | null = null;
  live = {
    go: (cat, tab) => { queued = { cat, tab }; },
    close: sheet.close,
  };
  void renderSettings(sheet.body, sheet, resolveCat(start, dataTab)).then((go) => {
    if (!live) return;
    live.go = go;
    if (queued) go(queued.cat, queued.tab);
  });
}

type Row = {
  title?: string;
  desc?: string;
  extra?: string;
  control?: string;
  wide?: string;
  labelFor?: string;
  titleId?: string;
  attrs?: string;
};

function settingsRow(r: Row): string {
  const id = r.titleId ? ` id="${r.titleId}"` : "";
  const title = r.title === undefined ? ""
    : r.labelFor ? `<label class="set-row-title" for="${r.labelFor}"${id}>${esc(r.title)}</label>`
    : `<span class="set-row-title"${id}>${esc(r.title)}</span>`;
  const text = title || r.desc || r.extra
    ? `<div class="set-row-text">${title}${r.desc ? `<p class="set-row-desc">${esc(r.desc)}</p>` : ""}${r.extra ?? ""}</div>`
    : "";
  return `<div class="set-row${r.wide !== undefined ? " set-row--wide" : ""}"${r.attrs ? ` ${r.attrs}` : ""}>${text}${
    r.control ? `<div class="set-row-ctl">${r.control}</div>` : ""}${
    r.wide !== undefined ? `<div class="set-row-wide">${r.wide}</div>` : ""}</div>`;
}

function settingsCard(rows: string[], opts: { heading?: string; foot?: string; bare?: boolean } = {}): string {
  return `<section class="set-card-wrap">${opts.heading ? `<h3 class="set-card-head">${esc(opts.heading)}</h3>` : ""}
    <div class="set-card${opts.bare ? " set-card--bare" : ""}">${rows.join("")}</div>${opts.foot ?? ""}</section>`;
}

const cardNote = (text: string, attrs = "") => `<p class="set-card-note"${attrs ? ` ${attrs}` : ""}>${esc(text)}</p>`;
const rowLine = (text: string, attrs = "") => `<p class="set-row-desc"${attrs ? ` ${attrs}` : ""}>${esc(text)}</p>`;

function paneHead(title: string, intro?: string): string {
  return `<h2>${esc(title)}</h2>${intro ? `<p class="hint">${esc(intro)}</p>` : ""}`;
}

async function renderSettings(
  el: HTMLElement,
  sheet: SheetHandle,
  start: SettingsCat = "general",
): Promise<(cat: SettingsCat | LegacyCat, tab?: DataTab) => void> {
  const U = COPY.ui.settingsUi;

  type Cat = { id: SettingsCat; label: string; desktop?: true; when?: () => boolean };
  const ALL_CATS: { label: string; cats: Cat[] }[] = [
    { label: U.groupApp, cats: [
      { id: "general", label: U.navGeneral },
      { id: "appearance", label: U.navAppearance },
      { id: "reading", label: U.navReading },
      { id: "shortcuts", label: U.navShortcuts },
    ] },
    { label: U.groupAccount, cats: [
      { id: "account", label: U.navAccount },
      { id: "spaces", label: U.navSpaces, when: () => !selfHosted() },
      { id: "storage", label: U.navStorage, desktop: true },
    ] },
    { label: U.groupConnections, cats: [
      { id: "apps", label: U.navApps },
      { id: "assistants", label: U.mcpRemote, desktop: true },
      { id: "terminal", label: U.navTerminal, desktop: true },
    ] },
    { label: U.groupData, cats: [
      { id: "import", label: COPY.ui.tools.import },
      { id: "share", label: U.navShare },
      { id: "graphmd", label: U.navGraphmd },
    ] },
    { label: U.groupSystem, cats: [
      { id: "about", label: U.navAbout },
    ] },
  ];
  const GROUPS = ALL_CATS
    .map((g) => ({ ...g, cats: g.cats.filter((c) => (!c.desktop || !WEB) && (!c.when || c.when())) }))
    .filter((g) => g.cats.length > 0);
  const CATS = GROUPS.flatMap((g) => g.cats);

  let active: SettingsCat = CATS.some((c) => c.id === start) ? start : "general";
  let toolsTab: DataTab = active === "share" ? "share" : "import";
  let cleanup: (() => void) | null = null;
  let foot: HTMLElement = sheet.foot;
  let paneGen = 0;
  const paneToken = () => { const g = paneGen; return () => g === paneGen && !sheet.closed; };

  function shell() {
    cleanup?.();
    cleanup = null;
    el.innerHTML = `
      <div class="settings">
        <nav class="settings-cats" aria-label="${esc(U.title)}">
          ${GROUPS.map((g, gi) => `<div class="settings-group" role="group" aria-labelledby="settings-group-${gi}">
            <p class="settings-group-head" id="settings-group-${gi}">${esc(g.label)}</p>
            ${g.cats.map((c) => `<button type="button" class="settings-cat${c.id === active ? " on" : ""}"
              data-cat="${c.id}"${c.id === active ? ' aria-current="page"' : ""}>${esc(c.label)}</button>`).join("")}
          </div>`).join("")}
          <span class="settings-cat-space"></span>
          <div class="settings-ver hint">Vinc ${esc(buildId)}</div>
        </nav>
        <div class="settings-pane">
          <div class="settings-main settings-body" id="settings-body"></div>
          <div class="sheet-foot settings-foot" id="settings-foot"></div>
        </div>
      </div>`;
    foot = el.querySelector<HTMLElement>("#settings-foot")!;
    el.querySelectorAll<HTMLElement>(".settings-cat").forEach((b) =>
      b.addEventListener("click", () => pick(b.dataset.cat as SettingsCat)));
    renderBody();
    el.querySelector<HTMLElement>(".settings-cat.on")?.focus({ preventScroll: true });
    revealActive();
  }

  function revealActive() {
    const nav = el.querySelector<HTMLElement>(".settings-cats");
    const on = nav?.querySelector<HTMLElement>(".settings-cat.on");
    if (!nav || !on) return;
    const pad = on.offsetHeight;
    if (nav.scrollHeight > nav.clientHeight) {
      const top = on.offsetTop, bottom = top + on.offsetHeight;
      const lastGroup = !on.closest(".settings-group")?.nextElementSibling?.matches(".settings-group");
      if (lastGroup) nav.scrollTop = nav.scrollHeight;
      else if (top - pad < nav.scrollTop) nav.scrollTop = Math.max(0, top - pad);
      else if (bottom + pad > nav.scrollTop + nav.clientHeight) nav.scrollTop = bottom + pad - nav.clientHeight;
    }
    if (nav.scrollWidth > nav.clientWidth) {
      const left = on.offsetLeft, right = left + on.offsetWidth;
      if (left < nav.scrollLeft) nav.scrollLeft = left;
      else if (right > nav.scrollLeft + nav.clientWidth) nav.scrollLeft = right - nav.clientWidth;
    }
  }

  function renderBody() {
    paneGen += 1;
    cleanup?.();
    cleanup = null;
    foot.innerHTML = "";
    const body = el.querySelector<HTMLElement>("#settings-body")!;
    body.scrollTop = 0;
    if (active === "general") renderGeneral(body);
    else if (active === "appearance") renderAppearance(body);
    else if (active === "reading") renderReading(body);
    else if (active === "shortcuts") renderShortcuts(body);
    else if (active === "account") renderAccount(body);
    else if (active === "spaces") renderSpaces(body);
    else if (active === "storage") renderStorage(body);
    else if (active === "apps") renderApps(body);
    else if (active === "assistants") renderAssistants(body);
    else if (active === "terminal") renderTerminal(body);
    else if (active === "import" || active === "share") renderData(body);
    else if (active === "graphmd") renderGraphmd(body);
    else renderAbout(body);
  }

  function pick(next: SettingsCat) {
    if (next === "import" || next === "share") toolsTab = next;
    if (next === active) return;
    active = next;
    el.querySelectorAll<HTMLElement>(".settings-cat").forEach((b) => {
      const on = b.dataset.cat === active;
      b.classList.toggle("on", on);
      if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    renderBody();
    revealActive();
  }

  function renderGeneral(body: HTMLElement) {
    const lang = cfg.lang === "en" ? "en" : "ko";
    const inSample = cfg.owner === "sample:demo";
    body.innerHTML = paneHead(U.navGeneral, U.generalIntro) + settingsCard([
      settingsRow({ title: U.language, desc: U.languageHint, labelFor: "s-lang", control: `
        <select id="s-lang" class="settings-select">
          <option data-lang-opt="ko" value="ko"${lang === "ko" ? " selected" : ""}>한국어</option>
          <option data-lang-opt="en" value="en"${lang === "en" ? " selected" : ""}>English</option>
        </select>` }),
    ], { foot: cardNote(U.languageReload) })
      + (inSample ? settingsCard([
        settingsRow({ title: U.sampleTitle, desc: U.sampleHint,
          control: `<button class="btn" id="s-leave-sample" type="button">${esc(U.sampleLeave)}</button>` }),
      ]) : "");
    body.querySelector<HTMLSelectElement>("#s-lang")!.addEventListener("change", (e) => {
      cfg.lang = (e.target as HTMLSelectElement).value as "en" | "ko";
      location.reload();
    });
    body.querySelector("#s-leave-sample")?.addEventListener("click", () => {
      cfg.owner = "tenant:local";
      location.reload();
    });
  }

  const THEME_OPTS = [
    { id: "light", label: U.themeLight },
    { id: "dark", label: U.themeDark },
    { id: "auto", label: U.themeSystem },
  ] as const;

  function renderAppearance(body: HTMLElement) {
    const now = storedTheme();
    body.innerHTML = paneHead(U.navAppearance, U.appearanceIntro) + settingsCard([
      settingsRow({ title: U.theme, desc: U.themeHint, titleId: "s-theme-t", control: `
        <span class="seg" role="group" aria-labelledby="s-theme-t">${THEME_OPTS.map((t) =>
          `<button type="button" class="chip${now === t.id ? " active" : ""}" data-theme-opt="${t.id}"
            aria-pressed="${now === t.id}">${esc(t.label)}</button>`).join("")}</span>` }),
    ]);
    const opts = [...body.querySelectorAll<HTMLElement>("[data-theme-opt]")];
    opts.forEach((b) => b.addEventListener("click", () => {
      opts.forEach((o) => {
        const on = o === b;
        o.classList.toggle("active", on);
        o.setAttribute("aria-pressed", String(on));
      });
      chooseTheme(b.dataset.themeOpt!);
    }));
  }

  function renderReading(body: HTMLElement) {
    const D = COPY.ui.docOpts;
    let doc = currentDocPrefs();
    const isDefault = () => (Object.keys(DOC_DEFAULTS) as (keyof DocPrefs)[]).every((k) => doc[k] === DOC_DEFAULTS[k]);
    const docRow = (k: keyof DocPrefs, label: string) => settingsRow({
      title: label, titleId: `s-doc-${k}-t`, control: `
        <span class="seg" role="group" aria-labelledby="s-doc-${k}-t">${(DOC_CHOICES[k] as readonly string[]).map((v) =>
          `<button type="button" class="chip${doc[k] === v ? " active" : ""}" data-dk="${k}" data-dv="${v}"
            aria-pressed="${doc[k] === v}">${esc(D.choice[v as keyof typeof D.choice])}</button>`).join("")}</span>` });
    const rem = loadPrefs().railW ?? shellRailW();
    const px = Math.round(rem * 16);
    const minPx = Math.round(RAIL_MIN * 16);
    const maxPx = Math.round(RAIL_MAX * 16);
    body.innerHTML = paneHead(U.navReading, U.readingIntro)
      + settingsCard([
        docRow("text", D.text), docRow("width", D.width), docRow("lines", D.lines),
        settingsRow({ title: U.readingDefaults, control:
          `<button class="btn" type="button" id="s-doc-reset"${isDefault() ? " disabled" : ""}>${esc(D.reset)}</button>` }),
      ], { foot: cardNote(D.note) })
      + settingsCard([
        settingsRow({ title: U.readingPane, desc: U.readingPaneHint, labelFor: "s-rail-w", control: `
          <span class="set-num"><input id="s-rail-w" type="number" min="${minPx}" max="${maxPx}" step="16" value="${px}" />
          <span aria-hidden="true">px</span></span>` }),
      ]);
    const reset = body.querySelector<HTMLButtonElement>("#s-doc-reset")!;
    const paint = () => {
      body.querySelectorAll<HTMLElement>("[data-dk]").forEach((b) => {
        const on = doc[b.dataset.dk as keyof DocPrefs] === b.dataset.dv;
        b.classList.toggle("active", on);
        b.setAttribute("aria-pressed", String(on));
      });
      reset.disabled = isDefault();
    };
    body.querySelectorAll<HTMLElement>("[data-dk]").forEach((b) => b.addEventListener("click", () => {
      doc = { ...doc, [b.dataset.dk!]: b.dataset.dv } as DocPrefs;
      setDocPrefs(doc);
      paint();
    }));
    reset.addEventListener("click", () => {
      doc = { ...DOC_DEFAULTS };
      setDocPrefs(doc);
      paint();
      body.querySelector<HTMLElement>("[data-dk]")?.focus();
    });
    body.querySelector<HTMLInputElement>("#s-rail-w")!.addEventListener("change", (e) => {
      const n = Number((e.target as HTMLInputElement).value);
      const next = Math.min(RAIL_MAX, Math.max(RAIL_MIN, n / 16));
      savePrefs({ ...loadPrefs(), railW: next });
      document.getElementById("shell")?.style.setProperty("--rail-size", `${next}rem`);
      (e.target as HTMLInputElement).value = String(Math.round(next * 16));
    });
  }

  function renderShortcuts(body: HTMLElement) {
    body.innerHTML = paneHead(U.navShortcuts, U.shortcutsIntro) + settingsCard(
      shortcutList().map((s) => settingsRow({ title: s.label, control: `<kbd class="set-kbd">${esc(s.keys)}</kbd>` })));
  }

  function renderAbout(body: HTMLElement) {
    body.innerHTML = paneHead(U.navAbout, U.aboutIntro) + settingsCard([
      settingsRow({ wide: `
        <div class="settings-about-id">
          <span class="brand-logo" aria-hidden="true"></span>
          <p class="settings-build">Vinc ${esc(buildId)}</p>
        </div>` }),
    ], { foot: cardNote(remote() ? COPY.sovereigntyWeb : COPY.sovereignty) });
  }

  function renderData(body: HTMLElement) {
    const T = COPY.ui.tools;
    const share = toolsTab === "share";
    body.innerHTML = paneHead(share ? U.navShare : T.import, share ? T.shareSub : T.importSub)
      + settingsCard([settingsRow({ wide: `<div id="settings-tools"></div>` })], { bare: !share });
    const pane = body.querySelector<HTMLElement>("#settings-tools")!;
    const alive = paneToken();
    void import("../tools").then((m) => {
      if (!alive() || !pane.isConnected) return;
      cleanup = m.mountTools(
        { el: sheet.el, body: pane, foot, close: sheet.close }, toolsTab);
    });
  }

  function renderGraphmd(body: HTMLElement) {
    body.innerHTML = paneHead(U.navGraphmd, U.graphmdIntro)
      + settingsCard([settingsRow({ wide: `<div id="settings-conv"></div>` })]);
    const pane = body.querySelector<HTMLElement>("#settings-conv")!;
    const alive = paneToken();
    void import("../conventions").then((m) => {
      if (!alive() || !pane.isConnected) return;
      void m.mountConventions(pane, { body: pane, foot, close: sheet.close });
    });
  }

  function renderAccount(body: HTMLElement) {
    const alive = paneToken();
    if (selfHosted()) {
      body.innerHTML = paneHead(U.navAccount, U.selfHostedIntro) + settingsCard([
        settingsRow({ title: U.account, desc: U.selfHostedSignedIn,
          control: `<button class="btn" id="sh-signout" type="button">${esc(U.acctSignOut)}</button>` }),
        settingsRow({ title: U.selfHostedSeats, extra: `<p class="set-row-desc" id="sh-seats" role="status"></p>` }),
      ]);
      body.querySelector("#sh-signout")!.addEventListener("click", () => { void selfHostedSignOut(); });
      void selfHostedSeats().then((s) => {
        const el = alive() ? body.querySelector<HTMLElement>("#sh-seats") : null;
        if (!el || !s) return;
        const day = (sec: unknown) => typeof sec === "number" ? new Date(sec * 1000).toLocaleDateString() : "";
        const used = Number(s.users_used) || 1, allowed = Number(s.users_allowed) || 1;
        el.textContent = s.revoked ? U.selfHostedSeatsRevoked
          : s.state === "paid" ? U.selfHostedSeatsPaid(used, allowed, day(s.last_check))
          : s.state === "grace" ? U.selfHostedSeatsGrace(used, allowed, day(s.last_check), day(s.expires_at))
          : U.selfHostedSeatsFree;
      });
      return;
    }
    if (remote()) {
      if (accountMode()) {
        const who = accountWho();
        body.innerHTML = paneHead(U.navAccount, U.accountIntro) + settingsCard([
          settingsRow({ title: U.account, desc: who ? U.webSignedAs(who) : U.acctSignedIn,
            extra: rowLine(U.acctSignOutHint),
            control: `<button class="btn" id="acct-signout" type="button">${esc(U.acctSignOut)}</button>` }),
        ]);
        body.querySelector("#acct-signout")!.addEventListener("click", () => {
          forgetAccount();
          forgetMemberKey();
          location.reload();
        });
        return;
      }
      body.innerHTML = paneHead(U.navAccount, U.accountIntro) + settingsCard([
        settingsRow({ title: U.account, extra: `<p class="set-row-desc" id="web-acct">…</p>` }),
      ]);
      const box = body.querySelector<HTMLElement>("#web-acct")!;
      api.me()
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => {
          if (!alive()) return;
          const u = d && d.user;
          if (!u) { box.textContent = U.webNotSignedIn; return; }
          const who = u.username ? "@" + u.username : u.email;
          box.innerHTML = `${esc(U.webSignedAs(who))} · <a href="/account/" target="_blank" rel="noopener">${esc(U.webManage)}</a>`;
        })
        .catch(() => { if (alive()) box.textContent = ""; });
      return;
    }

    body.innerHTML = paneHead(U.navAccount, U.accountIntro) + `<div id="acct-box"></div>`;
    const acctBox = body.querySelector<HTMLElement>("#acct-box")!;
    function drawAcct() {
      const who = accountWho();
      if (hasAccount()) {
        acctBox.innerHTML = settingsCard([
          settingsRow({ title: U.account, desc: U.acctConnected(who || ""),
            extra: rowLine(U.acctDisconnectHint)
              + rowLine(U.acctOnDisk, 'id="acct-ondisk" hidden')
              + `<p class="set-row-desc" id="acct-key-failure" role="status" aria-live="polite" hidden>${
                  esc(U.acctKeyFailed)} <button class="btn" id="acct-key-retry" type="button">${esc(U.acctKeyRetry)}</button></p>`,
            control: `<button class="btn" id="acct-disc" type="button">${esc(U.acctDisconnect)}</button>` }),
        ]);
        const onDisk = acctBox.querySelector<HTMLElement>("#acct-ondisk")!;
        const failure = acctBox.querySelector<HTMLElement>("#acct-key-failure")!;
        const retry = acctBox.querySelector<HTMLButtonElement>("#acct-key-retry")!;
        let checkingKey = false;
        async function checkKey() {
          if (checkingKey) return;
          checkingKey = true;
          retry.disabled = true;
          failure.hidden = true;
          try {
            await accountKey();
            if (!alive()) return;
            onDisk.hidden = !keyIsOnDisk();
          } catch {
            if (!alive()) return;
            onDisk.hidden = true;
            failure.hidden = false;
          } finally {
            checkingKey = false;
            retry.disabled = false;
          }
        }
        void checkKey();
        retry.addEventListener("click", () => void checkKey());
        acctBox.querySelector("#acct-disc")!.addEventListener("click", async () => {
          forgetAccount();
          await chooseThisDevice();
          if (alive()) renderBody();
        });
      } else {
        acctBox.innerHTML = settingsCard([
          settingsRow({ title: U.account, desc: U.acctOffline,
            extra: rowLine(U.acctConnectHint)
              + `<p class="set-row-desc" id="acct-result" role="status" aria-live="polite"></p>`,
            control: `<button class="btn" id="acct-connect" type="button">${esc(U.acctConnect)}</button>`
              + `<button class="set-link" id="acct-key-toggle" type="button" aria-expanded="false" aria-controls="acct-key-box">${esc(U.acctPasteKey)}</button>`,
            wide: `<div id="acct-key-box" class="acct-key-box" hidden>`
              + rowLine(U.syncKeyHint)
              + `<p class="s-keyrow"><input id="s-sync-key" class="set-input" type="password" placeholder="vinc_sk_…"`
              + ` aria-label="${esc(U.syncKey)}" autocomplete="off" /><button class="btn" id="s-sync-key-save" type="button">${esc(U.syncKeySave)}</button></p>`
              + rowLine("", 'id="s-sync-key-said" role="status" aria-live="polite" hidden')
              + `</div>` }),
        ]);
        acctBox.querySelector("#acct-connect")!.addEventListener("click", () => void startConnect());
        const keyToggle = acctBox.querySelector<HTMLButtonElement>("#acct-key-toggle")!;
        const keyBox = acctBox.querySelector<HTMLElement>("#acct-key-box")!;
        const keyInput = acctBox.querySelector<HTMLInputElement>("#s-sync-key")!;
        keyToggle.addEventListener("click", () => {
          const open = keyBox.hidden;
          keyBox.hidden = !open;
          keyToggle.setAttribute("aria-expanded", String(open));
          if (open) keyInput.focus();
        });
        const keySaid = acctBox.querySelector<HTMLElement>("#s-sync-key-said")!;
        let saving = false;
        const save = async () => {
          const v = keyInput.value.trim();
          if (!v || saving) return;
          saving = true;
          try {
            await setAccountKey(v);
            localStorage.removeItem("vinc.sync.email");
            localStorage.removeItem("vinc.sync.username");
            if (keyInput.value.trim() === v) keyInput.value = "";
            keySaid.textContent = U.syncKeySaved;
            keySaid.hidden = false;
            if (alive()) renderBody();
          } catch {
            keySaid.textContent = U.syncKeySaveFailed;
            keySaid.hidden = false;
          } finally {
            saving = false;
          }
        };
        acctBox.querySelector<HTMLElement>("#s-sync-key-save")!.addEventListener("click", save);
        keyInput.addEventListener("change", save);
        keyInput.addEventListener("keydown", (e) => { if (e.key === "Enter") save(); });
      }
    }

    async function startConnect() {
      const acctResult = acctBox.querySelector<HTMLElement>("#acct-result")!;
      const r = await connectAccount(() => { if (alive()) acctResult.textContent = U.acctConnecting; });
      if (!alive()) return;
      if (r === "connected") { renderBody(); return; }
      if (r === "expired") { acctResult.textContent = U.acctExpired; return; }
      if (r === "failed") acctResult.textContent = U.acctFail;
    }
    drawAcct();
  }

  function renderSpaces(body: HTMLElement) {
    const team = cfg.team;
    const online = remote();
    body.innerHTML = paneHead(U.navSpaces, online ? U.spacesIntro : U.spacesIntroLocal)
      + (online ? settingsCard([settingsRow({ title: U.space, desc: U.spaceHint }),
        ...(team ? [settingsRow({ title: U.notifyTitle, desc: U.notifyHint,
          extra: `<p class="set-row-desc" id="notify-line" role="status" aria-live="polite"></p>`,
          control: `<button class="btn" id="notify-open" type="button">${esc(U.notifyOpen)}</button>` })] : [])]) : "")
      + settingsCard([settingsRow({ wide: `<div id="template-add"></div>` })])
      + (online && !cfg.team ? settingsCard([settingsRow({ wide: `<div id="topic-conversion"></div>` })]) : "");
    const stops = [mountAddTemplate(body.querySelector<HTMLElement>("#template-add")!, team)];
    const conversion = body.querySelector<HTMLElement>("#topic-conversion");
    if (conversion) stops.push(mountTopicConversion(conversion));
    cleanup = () => stops.forEach((stop) => stop());
    if (team) mountNotifyRow(body, team);
  }

  function mountNotifyRow(body: HTMLElement, team: string) {
    const alive = paneToken();
    const line = body.querySelector<HTMLElement>("#notify-line")!;
    body.querySelector("#notify-open")!.addEventListener("click", () => { void openBrowser(teamNotifyPage(team)); });
    void call("/notify/status", undefined, undefined, { team })
      .then((raw) => readNotifyStatus(raw), () => null)
      .then((status) => { if (alive() && cfg.team === team) line.textContent = notifyLine(status, U); });
  }

  function renderStorage(body: HTMLElement) {
    body.innerHTML = paneHead(U.navStorage, U.storageIntro)
      + settingsCard([settingsRow({ wide: `<div id="st-box"></div>` })], { bare: true });
    mountStorage(body.querySelector<HTMLElement>("#st-box")!, { openAccount: () => go("account") });
  }

  const MCP_HOSTS = ["desktop", "code", "cursor", "codex"] as const;
  const MCP_KEY = "vinc.mcp.connected";
  const registeredHosts = new Set<string>(
    (() => { try { const v = JSON.parse(localStorage.getItem(MCP_KEY) || "[]"); return Array.isArray(v) ? v.filter((x) => typeof x === "string") : []; } catch { return []; } })());
  const keepHosts = () => { try { localStorage.setItem(MCP_KEY, JSON.stringify([...registeredHosts])); } catch {} }; // catch-allow: localStorage unavailable or quota exceeded
  const busyHosts = new Set<string>();
  const hostResults = new Map<string, string>();
  let paintConnections = () => {};

  function renderApps(body: HTMLElement) {
    const alive = paneToken();
    if (WEB) {
      body.innerHTML = paneHead(U.navApps) + `<div id="host-screen" class="host-screen"></div>`;
      void mountHostScreen(body.querySelector<HTMLElement>("#host-screen")!, { alive });
      return;
    }
    const rows = MCP_HOSTS.map((h) => settingsRow({
      title: U.mcpHosts[h],
      extra: `<p id="mcp-result-${h}" class="set-row-desc break-all" role="status" aria-live="polite"></p>`,
      control: `
        <button class="btn btn-quiet" id="mcp-rm-${h}" type="button"
                aria-label="${esc(U.mcpRemove(U.mcpHosts[h]))}">${esc(U.mcpRemoveAct)}</button>
        <button class="btn" id="mcp-add-${h}" type="button" disabled
                aria-label="${esc(U.mcpConnect(U.mcpHosts[h]))}">${esc(U.mcpConnectAct)}</button>`,
    }));
    body.innerHTML = paneHead(U.navApps) + `<div id="host-screen" class="host-screen"></div>`
      + settingsCard(rows, { heading: U.mcpHostsHeading,
        foot: cardNote(COPY.settings.mcp) + cardNote("", 'id="mcp-mode"') + cardNote(U.mcpOtherHint) });
    body.insertAdjacentHTML("beforeend", settingsCard([settingsRow({
      title: U.roleHostAuto, labelFor: "role-auto", desc: U.roleHostAutoHint,
      control: `<input type="checkbox" id="role-auto"${autoSyncOn() ? " checked" : ""}>`,
    })], { heading: U.roleHosts, foot: `<div id="role-hosts" class="set-card"></div>` + cardNote(U.roleHostsIntro) }));
    const hostScreen = () => mountHostScreen(body.querySelector<HTMLElement>("#host-screen")!, { alive, mcp: () => registeredHosts });
    void paintRoleHosts(body, alive, new Map(), () => void hostScreen());
    void hostScreen();
    body.querySelector<HTMLInputElement>("#role-auto")!.addEventListener("change", (e) => setAutoSync((e.target as HTMLInputElement).checked));
    let keyReady = !accountMode();
    function paintHost(client: string) {
      const add = body.querySelector<HTMLButtonElement>(`#mcp-add-${client}`);
      const remove = body.querySelector<HTMLButtonElement>(`#mcp-rm-${client}`);
      if (!add || !remove) return;
      const linked = registeredHosts.has(client);
      add.hidden = linked; remove.hidden = !linked;
      add.disabled = busyHosts.has(client) || !keyReady;
      remove.disabled = busyHosts.has(client);
      const result = rowResult(client);
      result.textContent = !keyReady ? U.mcpNoKey : hostResults.get(client) || (linked ? U.mcpConnectedHere : "");
    }
    function rowResult(client: string): HTMLElement {
      return body.querySelector<HTMLElement>(`#mcp-result-${client}`)!;
    }
    paintConnections = () => { for (const h of MCP_HOSTS) paintHost(h); };
    const mcpMode = body.querySelector<HTMLElement>("#mcp-mode")!;
    mcpMode.textContent = accountMode() ? U.mcpModeAccount : U.mcpModeLocal;
    if (accountMode()) {
      void mcpKeyPresent().then((ok) => {
        if (!alive()) return;
        keyReady = !accountMode() || ok;
        paintConnections();
      });
    } else paintConnections();
    async function mcpAction(action: "install" | "uninstall", client: string) {
      if (busyHosts.has(client) || (action === "install" && registeredHosts.has(client))) return;
      busyHosts.add(client); paintHost(client);
      const host = U.mcpHosts[client] || client;
      const say = (text: string) => {
        hostResults.set(client, text);
        const line = active === "apps" && !sheet.closed ? body.querySelector<HTMLElement>(`#mcp-result-${client}`) : null;
        if (line) line.textContent = text;
      };
      try {
        if (action === "install" && accountMode() && !(await mcpKeyPresent())) {
          keyReady = false; say(U.mcpNoKey); return;
        }
        const invoke = await shellInvoke();
        if (!invoke) { say(U.mcpNoShell); return; }
        say(action === "install" ? U.mcpInstalling : U.mcpRemoving);
        const raw = await invoke(
          action === "install" ? "mcp_install" : "mcp_uninstall", { client }) as unknown;
        let res: any = null;
        try { res = typeof raw === "string" ? JSON.parse(raw) : raw; } catch {} // catch-allow: non-JSON invoke response handled as null below
        const ok = action === "install" ? res?.registered === true : res?.removed === true;
        if (!ok && res?.command) {
          say(`${U.mcpNeedsCli(host)} ${res.command}`);
        } else if (!ok) {
          const nothing = action === "uninstall" && res?.removed === false;
          if (nothing) { registeredHosts.delete(client); keepHosts(); }
          say(nothing ? U.mcpNothing(host) : `${U.mcpFail}: ${res?.note || ""}`.trim());
        } else {
          if (action === "install") registeredHosts.add(client);
          else registeredHosts.delete(client);
          keepHosts();
          say(action === "install" ? U.mcpDone(host) : U.mcpRemoved(host));
        }
      } catch (e: any) {
        say(`${U.mcpFail}: ${messageOf(e)}`);
      } finally {
        busyHosts.delete(client);
        if (active === "apps" && !sheet.closed) { paintConnections(); void hostScreen(); }
      }
    }
    for (const h of MCP_HOSTS) {
      body.querySelector(`#mcp-add-${h}`)!.addEventListener("click", () => mcpAction("install", h));
      body.querySelector(`#mcp-rm-${h}`)!.addEventListener("click", () => mcpAction("uninstall", h));
    }
  }

  function renderAssistants(body: HTMLElement) {
    const alive = paneToken();
    const address = spaceMcpAddress(mcpUrl(), cfg.team);
    body.innerHTML = paneHead(U.mcpRemote, U.mcpRemoteHint) + settingsCard([
      settingsRow({ title: U.mcpRemoteHosts,
        extra: `<p class="set-row-desc break-all"><code>${esc(address)}</code></p>
          <p class="set-row-desc" id="mcp-remote-state" role="status" aria-live="polite"></p>`,
        control: `
          <button class="btn btn-quiet" id="mcp-remote-copy" type="button">${esc(U.mcpRemoteCopyAct)}</button>
          <button class="btn" id="mcp-remote-acct" type="button" hidden>${esc(U.acctConnect)}</button>` }),
    ]);
    const remoteState = body.querySelector<HTMLElement>("#mcp-remote-state")!;
    const remoteAcct = body.querySelector<HTMLButtonElement>("#mcp-remote-acct")!;
    function paintRemote() {
      const who = accountWho();
      const linked = hasAccount();
      remoteAcct.hidden = linked;
      remoteState.textContent = linked
        ? U.mcpRemoteSignedIn(who || "") : U.mcpRemoteNeedAccount;
    }
    body.querySelector("#mcp-remote-copy")!.addEventListener("click", async () => {
      let copied = true;
      try { await navigator.clipboard.writeText(address); } catch { copied = false; }
      if (alive()) remoteState.textContent = copied ? U.mcpRemoteCopied : U.mcpRemoteCopyFail;
    });
    remoteAcct.addEventListener("click", async () => {
      remoteState.textContent = U.acctConnecting;
      const r = await connectAccount();
      if (!alive()) return;
      if (r === "connected") paintRemote();
      else remoteState.textContent = r === "expired" ? U.acctExpired : U.acctFail;
    });
    paintRemote();
  }

  function renderTerminal(body: HTMLElement) {
    body.innerHTML = paneHead(U.navTerminal, U.cliHint) + `<div id="cli-box">${settingsCard([
      settingsRow({ title: U.cli,
        extra: rowLine(U.cliChecking, 'id="cli-state" role="status" aria-live="polite"')
          + `<p class="set-row-desc break-all" id="cli-note"></p>`,
        control: `
          <button class="btn btn-quiet" id="cli-rm" type="button" hidden>${esc(U.cliRemoveAct)}</button>
          <button class="btn" id="cli-add" type="button" hidden>${esc(U.cliInstallAct)}</button>` }),
    ])}</div>`;
    const box = body.querySelector<HTMLElement>("#cli-box")!;
    const alive = paneToken();
    const cliState = body.querySelector<HTMLElement>("#cli-state")!;
    const cliNote = body.querySelector<HTMLElement>("#cli-note")!;
    const cliAdd = body.querySelector<HTMLButtonElement>("#cli-add")!;
    const cliRm = body.querySelector<HTMLButtonElement>("#cli-rm")!;
    type CliStatus = { supported: boolean; linked: boolean; path: string; dir: string; on_path: boolean };
    function paintCli(st: CliStatus | null, err?: string) {
      if (!alive()) return;
      if (err) { cliState.textContent = `${U.cliFail}: ${err}`; return; }
      if (!st || !st.supported) {
        box.innerHTML = `<p class="set-lone">${esc(st ? U.cliUnsupported : U.mcpNoShell)}</p>`;
        return;
      }
      cliState.textContent = st.linked ? U.cliLinked(st.path) : U.cliMissing;
      cliNote.textContent = st.linked && !st.on_path ? U.cliPathWarn(st.dir) : "";
      cliAdd.hidden = st.linked;
      cliRm.hidden = !st.linked;
    }
    async function cliAction(cmd: "cli_link_status" | "cli_link_install" | "cli_link_remove") {
      const invoke = await shellInvoke();
      if (!invoke) { paintCli(null); return; }
      try { paintCli(await invoke(cmd) as any); }
      catch (e: any) { paintCli(null, messageOf(e)); }
    }
    cliAdd.addEventListener("click", () => cliAction("cli_link_install"));
    cliRm.addEventListener("click", () => cliAction("cli_link_remove"));
    void cliAction("cli_link_status");
  }

  function go(cat: SettingsCat | LegacyCat, tab?: DataTab) {
    const next = resolveCat(cat, tab);
    pick(CATS.some((c) => c.id === next) ? next : "general");
  }
  shell();
  return go;
}

async function paintRoleHosts(body: HTMLElement, alive: () => boolean, notes: Map<string, string> = new Map(),
                              changed: () => void = () => {}): Promise<void> {
  const U = COPY.ui.settingsUi;
  const box = body.querySelector<HTMLElement>("#role-hosts");
  if (!box) return;
  const rows = await listHosts();
  if (!alive() || !box.isConnected) return;
  if (!rows) { box.innerHTML = settingsRow({ desc: U.mcpNoShell }); return; }
  box.innerHTML = rows.map((h) => settingsRow({
    title: h.label,
    extra: `<p class="set-row-desc break-all">${esc(h.enabled ? U.roleHostOn(h.dirs.join(", ")) : U.roleHostOff)}</p>`
      + `<p class="set-row-desc" role="status" aria-live="polite" data-host-note="${esc(h.id)}">${notes.get(h.id) || ""}</p>`,
    control: `${h.enabled ? `<button class="btn btn-quiet" type="button" data-host-off="${esc(h.id)}">${esc(U.roleHostStop)}</button>` : ""}
      <button class="btn" type="button" data-host-pick="${esc(h.id)}">${esc(U.roleHostPick)}</button>`,
  })).join("");
  box.onclick = (e) => {
    const t = e.target as HTMLElement;
    const pick = t.closest<HTMLButtonElement>("[data-host-pick]"), off = t.closest<HTMLButtonElement>("[data-host-off]");
    const btn = pick || off;
    if (!btn) return;
    const host = (pick ? pick.dataset.hostPick : off!.dataset.hostOff) || "";
    btn.disabled = true;
    void (pick ? pickHostFolder(host) : turnHostOff(host)).then((res) => {
      const s = syncState(res);
      const next = new Map(notes);
      if (s.kind === "failed") next.set(host, failLines(s.fails.map((f) => ({ ...f, host: f.host || host }))));
      else next.delete(host);
      void paintRoleHosts(body, alive, next, changed);
      changed();
    });
  };
}
