import { api, cfg, logError, WEB } from "./api";
import { COPY } from "./copy";
import { esc, openSheet, sheetProgress } from "./components";
import { stepTab } from "./tabs";
import { applyRoles, failLines, listHosts, syncState, type HostRow } from "./role-sync";
import { cannotEnforce } from "./agent-test";
import { hostLine } from "./agent-editor";
import type { Adapter } from "./hosts";

export type RoleExportFile = { filename: string; mime: string; text: string | null; bytes: Uint8Array; path?: string };

export type HostOption = { id: string; label: string; format: string; kind: string; file: string; scope: string;
  other: boolean; adapter: Adapter };

const OTHER_KINDS = ["bundle", "read"];
const KIND_ORDER = ["file", "section", "paste"];
const rank = (o: HostOption): number => { const i = KIND_ORDER.indexOf(o.kind); return i < 0 ? KIND_ORDER.length : i; };

export function exportFile(out: any): RoleExportFile | null {
  if (!out || out.executed !== true || typeof out.content !== "string" || typeof out.filename !== "string") return null;
  const name = out.filename.split("/").pop() || out.filename;
  const path = typeof out.path === "string" && out.path ? out.path : undefined;
  if (out.encoding === "base64") {
    const raw = atob(out.content);
    const bytes = Uint8Array.from(raw, (c) => c.charCodeAt(0));
    return { filename: name, mime: out.mime || "application/octet-stream", text: null, bytes, path };
  }
  return { filename: name, mime: out.mime || "text/markdown; charset=utf-8", text: out.content,
           bytes: new TextEncoder().encode(out.content), path };
}

export function hostOptions(res: any): HostOption[] {
  const rows: any[] = res?.executed && Array.isArray(res.hosts) ? res.hosts : [];
  const out = rows.filter((a) => a && typeof a.id === "string" && typeof a.delivery?.format === "string")
    .map((a): HostOption => {
      const d = a.delivery;
      const kind = String(d.kind || "");
      return { id: a.id, label: String(a.label || a.id), format: d.format, kind, file: String(d.file || ""),
               scope: String(d.scope_hint || ""), other: OTHER_KINDS.includes(kind), adapter: a as Adapter };
    });
  return [...out.filter((o) => !o.other).sort((a, b) => rank(a) - rank(b)), ...out.filter((o) => o.other)];
}

export function fileOf(o: HostOption, name: string): string {
  return o.file.split("{name}").join(name);
}

export function whereOf(o: HostOption, path = ""): string {
  const W = COPY.ui.home.rxWhere;
  if (o.kind === "section") return W.section(o.file);
  if (o.kind === "paste") return W.paste;
  if (o.kind === "read") return W.read;
  if (o.kind === "bundle") return W.bundle;
  if (o.scope) return W.folder(o.scope);
  if (path.includes("/")) return W.folder(path.slice(0, path.lastIndexOf("/")));
  return W.file;
}

export function rowHint(o: HostOption, name: string): string {
  const file = fileOf(o, name);
  return file ? `${file} · ${whereOf(o)}` : whereOf(o);
}

export function stepRadio<K extends string>(keys: readonly K[], current: K, key: string): K | null {
  const map: Record<string, string> = { ArrowDown: "ArrowRight", ArrowUp: "ArrowLeft" };
  return stepTab(keys, current, map[key] || key);
}

export function download(file: RoleExportFile): void {
  const blob = new Blob([file.bytes as BlobPart], { type: file.mime });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = file.filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 0);
}

export function enforcedLines(a: Adapter, id: string, props: Record<string, unknown>): string[] {
  const T = COPY.ui.agentTest;
  const l = hostLine(a, id, props);
  return ([[T.fieldModel, l.model], [T.fieldEffort, l.effort], [T.fieldLimit, l.limit]] as const)
    .filter(([, c]) => c.state === "enforced" && c.value).map(([label, c]) => `${label}: ${c.value}`);
}

function optionRow(o: HostOption, name: string, on: boolean): string {
  const H = COPY.ui.home;
  return `<button type="button" class="rx-row" role="radio" aria-checked="false" tabindex="-1" data-host="${esc(o.id)}">
    <span class="rx-dot" aria-hidden="true"></span>
    <span class="rx-text"><span class="rx-name">${esc(o.label)}${on ? ` <span class="settings-state on">${esc(H.rxOn)}</span>` : ""}</span>
    <span class="rx-hint">${esc(rowHint(o, name))}</span></span></button>`;
}

function listHtml(opts: HostOption[], name: string, desk: HostRow[] | null): string {
  const H = COPY.ui.home;
  const on = new Set((desk || []).filter((d) => d.enabled).map((d) => d.id));
  const hosts = opts.filter((o) => !o.other), other = opts.filter((o) => o.other);
  return `<div class="rx-list" role="radiogroup" aria-labelledby="rx-hosts-h">
    <p class="rx-group-h" id="rx-hosts-h">${esc(H.rxHosts)}</p>
    ${hosts.map((o) => optionRow(o, name, on.has(o.id))).join("")}
    ${other.length ? `<p class="rx-group-h rx-group-other" aria-hidden="true">${esc(H.rxOther)}</p>
    ${other.map((o) => optionRow(o, name, false)).join("")}` : ""}</div>`;
}

function summaryHtml(o: HostOption, f: RoleExportFile, enforced: string[], cannot: string[] | null, install: HostRow | null): string {
  const H = COPY.ui.home;
  const where = install ? H.rxInstallWhere(install.dirs[0] || "") : whereOf(o, f.path || "");
  const list = (xs: string[]) => `<ul class="rx-list-plain">${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  const rules = o.other || cannot === null ? "" : `
    <div class="rx-fact"><p class="rx-k">${esc(H.rxEnforced)}</p>${enforced.length ? list(enforced) : `<p class="hint">${esc(H.rxEnforcedNone)}</p>`}</div>
    <div class="rx-fact"><p class="rx-k">${esc(H.rxNotEnforced)}</p>${cannot.length ? list(cannot) : `<p class="hint">${esc(H.rxNotEnforcedNone)}</p>`}</div>`;
  return `<div class="rx-fact"><p class="rx-k">${esc(H.rxFile)}</p><p class="rx-v"><code>${esc(f.filename)}</code></p></div>
    <div class="rx-fact"><p class="rx-k">${esc(H.rxPlace)}</p><p class="rx-v">${esc(where)}</p></div>${rules}
    ${f.text === null ? `<p class="hint">${esc(H.agentsExportBinary)}</p>`
      : `<details class="rx-file"><summary>${esc(H.rxShow)}</summary><pre class="role-export-text" tabindex="0">${esc(f.text)}</pre></details>`}`;
}

export function openRoleExportSheet(id: string, title: string): void {
  const H = COPY.ui.home;
  const name = id.replace(/^concept:/, "");
  const sheet = openSheet({ title: H.agentsExportTitle(title), subtitle: H.agentsExportSub, size: "write" });
  sheet.el.querySelector(".sheet")?.classList.add("rx-sheet");
  sheet.body.innerHTML = `<div class="rx"><div class="rx-pick">${sheetProgress(H.agentsExportLoading)}</div>
    <div class="rx-summary" aria-live="polite"></div></div>`;
  sheet.foot.innerHTML = `<p class="rx-note hint" role="status" aria-live="polite"></p><span class="sheet-gap"></span>
    <button class="btn" id="rx-copy" type="button" hidden>${esc(H.agentsExportCopy)}</button>
    <button class="btn" id="rx-download" type="button" hidden>${esc(H.agentsExportDownload)}</button>
    <button class="btn btn-primary" id="rx-main" type="button" disabled>${esc(H.agentsExportDownload)}</button>`;
  const pickBox = sheet.body.querySelector<HTMLElement>(".rx-pick")!;
  const pane = sheet.body.querySelector<HTMLElement>(".rx-summary")!;
  const note = sheet.foot.querySelector<HTMLElement>(".rx-note")!;
  const main = sheet.foot.querySelector<HTMLButtonElement>("#rx-main")!;
  const dl = sheet.foot.querySelector<HTMLButtonElement>("#rx-download")!;
  const cp = sheet.foot.querySelector<HTMLButtonElement>("#rx-copy")!;
  let opts: HostOption[] = [];
  let desk: HostRow[] | null = null;
  let props: Record<string, unknown> = {};
  let chosen = "";
  let file: RoleExportFile | null = null;
  let installTo: HostRow | null = null;
  let seq = 0;

  const radios = () => [...pickBox.querySelectorAll<HTMLElement>('[role="radio"]')];
  const mark = (host: string) => radios().forEach((r) => {
    const on = r.dataset.host === host;
    r.setAttribute("aria-checked", String(on));
    r.setAttribute("tabindex", on ? "0" : "-1");
  });
  const pick = async (host: string, reveal = false) => {
    const o = opts.find((x) => x.id === host);
    if (!o) return;
    const mine = ++seq;
    chosen = host;
    mark(host);
    file = null;
    note.textContent = "";
    main.disabled = true;
    dl.hidden = cp.hidden = true;
    pane.innerHTML = sheetProgress(H.agentsExportLoading);
    const [out, rules] = await Promise.all([
      api.roleExport(cfg.owner, id, o.format).catch(() => null),
      o.other ? Promise.resolve(null) : api.roleRuleLines(cfg.owner, id, o.id).catch(() => null),
    ]);
    if (mine !== seq || sheet.closed) return;
    const got = exportFile(out);
    if (!got) { pane.innerHTML = `<div class="error-banner">${esc(H.agentsExportFail)}</div>`; return; }
    file = got;
    const row = !WEB && desk ? desk.find((d) => d.id === o.id && d.enabled) || null : null;
    installTo = row;
    const enforced = o.other ? [] : enforcedLines(o.adapter, id, props);
    const cannot = o.other ? null : cannotEnforce(o.adapter, id, props, rules?.executed ? rules : null);
    pane.innerHTML = summaryHtml(o, got, enforced, cannot, row);
    main.textContent = row ? H.rxInstall : H.agentsExportDownload;
    main.disabled = false;
    dl.hidden = !row;
    cp.hidden = got.text === null;
    if (reveal && matchMedia("(max-width: 40rem)").matches) pane.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };

  pickBox.addEventListener("click", (e) => {
    const r = (e.target as HTMLElement).closest<HTMLElement>('[role="radio"]');
    if (r?.dataset.host) void pick(r.dataset.host, true);
  });
  pickBox.addEventListener("keydown", (e) => {
    const keys = opts.map((o) => o.id);
    const next = stepRadio(keys, chosen, e.key);
    if (!next) return;
    e.preventDefault();
    void pick(next);
    pickBox.querySelector<HTMLElement>(`[data-host="${CSS.escape(next)}"]`)?.focus();
  });
  main.addEventListener("click", () => {
    if (!file) return;
    if (!installTo) { download(file); return; }
    const host = opts.find((o) => o.id === chosen);
    main.disabled = true;
    note.textContent = H.rxInstalling;
    void applyRoles({ host: chosen }).then((res) => {
      if (sheet.closed) return;
      main.disabled = false;
      const s = syncState(res);
      if (s.kind === "failed") note.innerHTML = failLines(s.fails);
      else note.textContent = H.rxInstalled(host?.label || chosen);
    });
  });
  dl.addEventListener("click", () => { if (file) download(file); });
  cp.addEventListener("click", () => {
    if (!file || file.text === null) return;
    void navigator.clipboard.writeText(file.text).then(() => {
      cp.textContent = H.agentsCopied;
      setTimeout(() => { if (cp.isConnected) cp.textContent = H.agentsExportCopy; }, 1600);
    }).catch((e) => logError("role-export.copy", e));
  });

  void Promise.all([
    api.roleHosts(cfg.owner).catch(() => null),
    WEB ? Promise.resolve(null) : listHosts().catch(() => null),
    api.role(cfg.owner, id).catch(() => null),
  ]).then(([h, d, role]) => {
    if (sheet.closed) return;
    opts = hostOptions(h);
    desk = d;
    props = role?.node?.props && typeof role.node.props === "object" ? role.node.props : {};
    if (!opts.length) { pickBox.innerHTML = `<div class="error-banner">${esc(H.rxNoHosts)}</div>`; return; }
    pickBox.innerHTML = listHtml(opts, name, desk);
    const on = new Set((desk || []).filter((x) => x.enabled).map((x) => x.id));
    void pick((opts.find((o) => on.has(o.id)) || opts[0]).id);
  });
}
