import { api, cfg, logError, shellInvoke, WEB, messageOf } from "./api";
import { download, exportFile, hostOptions, rowHint, type HostOption, type RoleExportFile } from "./role-export";
import { toggleChoiceMenu } from "./choice-menu";
import { storedTab, storeTab } from "./tabs";
import { COPY } from "./copy";
import { esc } from "./components";

export const ROLE_SYNC_AUTO_KEY = "vinc.roleSync.auto";
export const ROLE_SYNC_EVENT = "vinc:role-sync";
export const ROLE_SYNC_DELAY = 1500;

export type HostRow = { id: string; label: string; enabled: boolean; dirs: string[] };
export type HostFail = { host: string; why: string };
export type SyncState = { kind: "none" | "stale" | "done" | "failed"; fails: HostFail[] };

export function autoSyncOn(): boolean {
  try { return localStorage.getItem(ROLE_SYNC_AUTO_KEY) === "1"; } catch { return false; }
}

export function setAutoSync(on: boolean): void {
  try { if (on) localStorage.setItem(ROLE_SYNC_AUTO_KEY, "1"); else localStorage.removeItem(ROLE_SYNC_AUTO_KEY); } catch {} // catch-allow: localStorage unavailable or quota exceeded
}

export const MALFORMED = "vinc gave an answer the app could not read";

export function parse(raw: unknown): any {
  if (typeof raw !== "string") return raw ?? { executed: false, error: MALFORMED };
  try { return JSON.parse(raw) ?? { executed: false, error: MALFORMED }; } catch { return { executed: false, error: MALFORMED }; }
}

export function syncState(res: any): SyncState {
  const hosts: any[] = Array.isArray(res?.hosts) ? res.hosts : [];
  if (!hosts.length) {
    if (res && res.executed === false) return { kind: "failed", fails: [{ host: "", why: String(res.error?.message || res.error || "") }] };
    return { kind: "none", fails: [] };
  }
  const fails = hosts.filter((h) => h?.status === "failed")
    .map((h) => ({ host: String(h.host || ""), why: String(h.error || "") }));
  if (fails.length) return { kind: "failed", fails };
  if (hosts.some((h) => h?.status === "stale")) return { kind: "stale", fails: [] };
  return { kind: "done", fails: [] };
}

export function hostRows(res: any): HostRow[] {
  const rows: any[] = Array.isArray(res?.hosts) ? res.hosts : [];
  return rows.filter((r) => r?.available && r?.syncable)
    .map((r) => ({ id: String(r.id), label: String(r.label || r.id), enabled: !!r.enabled, dirs: (r.dirs || []).map(String) }));
}

async function run(cmd: string, args?: Record<string, unknown>): Promise<any> {
  const invoke = await shellInvoke();
  if (!invoke) return null;
  try { return parse(await invoke(cmd, args)); }
  catch (e) { return { executed: false, error: messageOf(e) }; }
}

export const listHosts = async (): Promise<HostRow[] | null> => {
  const res = await run("hosts_list");
  return res ? hostRows(res) : null;
};

export async function pickHostFolder(host: string): Promise<any> {
  const invoke = await shellInvoke();
  if (!invoke) return null;
  let dir: unknown;
  try { dir = await invoke("host_pick_folder"); } catch (e) { return { executed: false, error: messageOf(e) }; }
  if (!dir || typeof dir !== "string") return null;
  return applyRoles({ dir, host });
}

export const turnHostOff = (host: string): Promise<any> => run("host_off", { host });

export async function applyRoles(args: { dir?: string; host?: string; check?: boolean } = {}): Promise<any> {
  const res = await run("roles_sync", args);
  if (!args.check) window.dispatchEvent(new CustomEvent(ROLE_SYNC_EVENT, { detail: res }));
  return res;
}

let timer: ReturnType<typeof setTimeout> | null = null;

export function rolesSaved(): void {
  if (WEB || !autoSyncOn()) return;
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => { timer = null; void applyRoles(); }, ROLE_SYNC_DELAY);
}

export function failLines(fails: HostFail[]): string {
  const U = COPY.ui.settingsUi;
  return fails.map((f) => `<span class="role-sync-fail">${esc(U.roleHostFail(f.host, f.why))}</span>`).join(" ");
}

export function mountSyncLine(el: HTMLElement, roles: () => string[] = () => []): void {
  const U = COPY.ui.settingsUi;
  if (WEB) { mountWebSync(el, roles); return; }
  const paint = (s: SyncState) => {
    if (!el.isConnected) return;
    if (s.kind === "none") el.innerHTML = `<span>${esc(U.roleSyncNoFolder)}</span> <button type="button" class="btn btn-quiet" data-sync="pick">${esc(U.roleSyncPick)}</button>`;
    else if (s.kind === "stale") el.innerHTML = `<span>${esc(U.roleSyncStale)}</span> <button type="button" class="btn" data-sync="now">${esc(U.roleSyncNow)}</button>`;
    else if (s.kind === "failed") el.innerHTML = `${failLines(s.fails)} <button type="button" class="btn" data-sync="now">${esc(U.roleSyncNow)}</button>`;
    else el.innerHTML = `<span>${esc(U.roleSyncDone)}</span>`;
    el.dataset.state = s.kind;
  };
  const check = async () => { const res = await applyRoles({ check: true }); if (res) paint(syncState(res)); };
  el.addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-sync]");
    if (!b) return;
    if (b.dataset.sync === "pick") { void import("./surfaces/settings").then((m) => m.openSettings("apps")); return; }
    b.disabled = true;
    el.innerHTML = `<span>${esc(U.roleSyncBusy)}</span>`;
    void applyRoles().then((res) => { const s = syncState(res); if (s.kind === "failed") paint(s); else void check(); });
  });
  const onSync = (e: Event) => {
    if (!el.isConnected) { window.removeEventListener(ROLE_SYNC_EVENT, onSync); return; }
    const s = syncState((e as CustomEvent).detail);
    if (s.kind === "failed") paint(s); else void check();
  };
  window.addEventListener(ROLE_SYNC_EVENT, onSync);
  void check();
}

export function syncCommand(space: string): string {
  return `vinc --space ${space || "personal"} role sync`;
}

export type SectionPart = { name: string; rev: unknown; hash: unknown; content: string };

export function sectionText(part: SectionPart, space: string): string {
  const body = part.content.replace(/\n*$/, "").split("\n").map((l) => l.replace(/\r$/, ""));
  return [`<!-- vinc role section: space ${space}, ${part.name} rev ${part.rev}, contract hash ${part.hash} -->`,
    ...body, `<!-- vinc role section end: space ${space}, ${part.name} -->`].join("\n") + "\n";
}

export function joinSections(parts: SectionPart[], space: string): RoleExportFile {
  const text = parts.map((p) => sectionText(p, space)).join("\n");
  return { filename: "AGENTS.md", mime: "text/markdown; charset=utf-8", text, bytes: new TextEncoder().encode(text) };
}

export async function hostFiles(format: string, ids: string[], section = false): Promise<RoleExportFile[] | null> {
  const got: RoleExportFile[] = [];
  const parts: SectionPart[] = [];
  for (const id of ids) {
    let out: any = null;
    try { out = await api.roleExport(cfg.owner, id, format); } catch { out = null; }
    const f = exportFile(out);
    if (!f) return null;
    got.push(f);
    parts.push({ name: String(out.id || id).replace(/^concept:/, ""), rev: out.rev, hash: out.hash, content: f.text || "" });
  }
  return section ? [joinSections(parts, cfg.team || "personal")] : got;
}

export const ROLE_SYNC_CARD_KEY = "vinc.roleSync.card";

export function mountWebSync(el: HTMLElement, roles: () => string[]): void {
  const U = COPY.ui.settingsUi;
  const cmd = syncCommand(cfg.team);
  const open = storedTab(ROLE_SYNC_CARD_KEY, ["open", "closed"] as const, "open") === "open";
  el.dataset.state = "web";
  el.classList.remove("hint");
  el.removeAttribute("role");
  el.removeAttribute("aria-live");
  el.innerHTML = `<details class="rs-card"${open ? " open" : ""}><summary class="rs-head">${esc(U.roleSyncCardTitle)}</summary>
    <ul class="rs-ways">
      <li class="rs-way"><p class="rs-way-h">${esc(U.roleSyncWayDesktop)} <span class="settings-state on">${esc(U.roleSyncRecommended)}</span></p>
        <div class="rs-dl"><p class="hint rs-way-b">${esc(U.roleSyncDesktopHint)}</p>
          <a class="btn" href="https://vincs.io/download/" target="_blank" rel="noopener noreferrer">${esc(U.roleSyncGetDesktop)}</a></div></li>
      <li class="rs-way"><p class="rs-way-h">${esc(U.roleSyncWayTerminal)}</p>
        <div class="rs-cmd"><code class="role-sync-cmd">${esc(cmd)}</code>
          <button type="button" class="btn btn-quiet rs-copy" data-sync="copy" aria-label="${esc(U.roleSyncCopyCmd)}">${esc(U.roleSyncCopy)}</button></div></li>
      <li class="rs-way"><p class="rs-way-h">${esc(U.roleSyncWayDownload)}</p>
        <div class="rs-dl"><p class="hint rs-way-b">${esc(U.roleSyncDownloadHint)}</p>
          <button type="button" class="btn" data-sync="download" aria-haspopup="menu" aria-expanded="false">${esc(U.roleSyncDownloadFor)}</button></div></li>
    </ul>
    <p class="role-sync-note hint" role="status" aria-live="polite"></p></details>`;
  const details = el.querySelector<HTMLDetailsElement>(".rs-card")!;
  const note = el.querySelector<HTMLElement>(".role-sync-note")!;
  details.addEventListener("toggle", () => storeTab(ROLE_SYNC_CARD_KEY, details.open ? "open" : "closed"));
  let hosts: HostOption[] | null = null;
  const fetchHosts = async (): Promise<HostOption[]> => {
    if (!hosts || !hosts.length) hosts = hostOptions(await api.roleHosts(cfg.owner).catch(() => null)).filter((o) => !o.other);
    return hosts;
  };
  const grab = (b: HTMLButtonElement, o: HostOption) => {
    const ids = roles();
    if (!ids.length) { note.textContent = U.roleSyncNoRoles; return; }
    b.disabled = true;
    note.textContent = U.roleSyncPreparing;
    void hostFiles(o.format, ids, o.kind === "section").then((files) => {
      b.disabled = false;
      if (!files) { note.textContent = U.roleSyncDlFail; return; }
      files.forEach(download);
      note.textContent = U.roleSyncSaved(files.length, o.label);
    });
  };
  el.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    if (t.closest('[data-sync="copy"]')) {
      void navigator.clipboard.writeText(cmd).then(() => { note.textContent = U.roleSyncCopied; }).catch((e) => logError("role-sync.copy", e));
      return;
    }
    const b = t.closest<HTMLButtonElement>('[data-sync="download"]');
    if (!b) return;
    void fetchHosts().then((list) => {
      if (!list.length) { note.textContent = U.roleSyncDlFail; return; }
      toggleChoiceMenu(b, { label: U.roleSyncDownloadMenu, current: "", width: 20,
        choices: list.map((o) => ({ value: o.id, label: o.label, hint: rowHint(o, U.roleSyncAnyName) })),
        choose: (v) => { const o = list.find((x) => x.id === v); if (o) grab(b, o); } });
    });
  });
}
