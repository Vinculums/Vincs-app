import { api, canWriteHere, cfg, logError, teamsApi } from "./api";
import { COPY } from "./copy";
import { esc, sheetActions, sheetProgress, type SheetHandle } from "./components";
import { renderIntake } from "./surfaces/intake";
import { viewHooks } from "./view-hooks";

type Tab = "import" | "share";

const OP_TIMEOUT = 12_000;
function withTimeout<T>(p: Promise<T>, ms = OP_TIMEOUT): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const t = window.setTimeout(() => reject(new Error("timeout")), ms);
    p.then((v) => { window.clearTimeout(t); resolve(v); },
           (e) => { window.clearTimeout(t); reject(e); });
  });
}

export function openTools(tab: Tab = "import") {
  void import("./surfaces/settings").then((m) => m.openSettings("data", tab));
}

export function mountTools(host: SheetHandle, tab: Tab = "import"): () => void {
  const pane = host.body;
  host.foot.innerHTML = "";
  if (tab === "share") { void renderShare(pane, host); return () => {}; }
  void canWriteHere().catch(() => true).then((ok) => {
    if (!pane.isConnected) return;
    if (!ok) { pane.innerHTML = `<p class="hint">${esc(COPY.ui.settingsUi.readOnlySpace)} ${esc(COPY.ui.settingsUi.readOnlyShareStill)}</p>`; return; }
    renderImport(pane, host);
  });
  return () => {};
}

function renderImport(pane: HTMLElement, _sheet: SheetHandle) {
  renderIntake(pane, { withHeader: false, withNewDoc: false });
}

async function renderShare(pane: HTMLElement, sheet: SheetHandle, srcTeam?: string) {
  const T = COPY.ui.tools;
  const S = COPY.ui.settingsUi;
  const P = COPY.ui.packsUi;
  const here = viewHooks();
  const src = srcTeam ?? cfg.team;
  const sameSpace = src === cfg.team;
  pane.innerHTML = sheetProgress(COPY.ui.common.loading);
  let teams: Awaited<ReturnType<typeof teamsApi.list>> = [];
  try { teams = await withTimeout(teamsApi.list()); } catch (e) { logError("tools.teams", e); }
  let domains: string[] = [];
  try {
    const res: any = await withTimeout(api.domains(cfg.owner, { team: src || null }));
    domains = (res.rows || []).map((r: any) => r.domain).filter(Boolean);
  } catch (e) { logError("tools.domains", e); }
  if (!pane.isConnected) return;
  const spaceRow = teams.length ? `
    <label class="list-row tools-opt">
      <span class="title">${esc(T.source)}</span>
      <select id="tl-space">
        <option value=""${src ? "" : " selected"}>${esc(S.spacePersonal)}</option>
        ${teams.map((t) => t.status === "active"
          ? `<option value="${esc(t.id)}"${t.id === src ? " selected" : ""}>${esc(t.name)}</option>`
          : `<option value="${esc(t.id)}" disabled>${esc(t.name)} (${esc(T.sourceOff)})</option>`
        ).join("")}
      </select></label>
    <p class="hint">${esc(T.sourceNote)}</p>` : "";
  const hereOn = !!here && sameSpace;
  pane.innerHTML = `
    ${spaceRow}
    <p class="hint rail-sec">${esc(T.scope)}</p>
    <label class="list-row tools-opt"><input type="radio" name="tl-scope" value="all" checked />
      <span class="title">${esc(T.scopeAll)}</span></label>
    <label class="list-row tools-opt"${domains.length ? "" : ' style="opacity:.5"'}>
      <input type="radio" name="tl-scope" value="topic" ${domains.length ? "" : "disabled"} />
      <span class="title">${esc(T.scopeTopic)}</span>
      <select id="tl-topic" aria-label="${esc(T.scopeTopic)}" ${domains.length ? "" : "disabled"}>
        ${domains.map((d) => `<option value="${esc(d)}">${esc(d)}</option>`).join("")}
      </select></label>
    <label class="list-row tools-opt"${hereOn ? "" : ' style="opacity:.5"'}>
      <input type="radio" name="tl-scope" value="here" ${hereOn ? "" : "disabled"} />
      <span class="title">${esc(T.scopeHere)}</span>
      ${hereOn ? "" : `<span class="hint">${esc(here ? T.sourceOff : T.scopeHereOff)}</span>`}</label>
    <div class="tools-preview" id="tl-preview" aria-live="polite"></div>
    <p class="pack-backup">
      <button class="pack-linkbtn" id="tl-backup">${esc(P.backupLink)}</button>
      <span class="hint">${esc(P.backupDesc)}</span>
    </p>
    <div id="tl-backup-msg" role="status"></div>`;
  pane.querySelector("#tl-space")?.addEventListener("change", (e) =>
    void renderShare(pane, sheet, (e.target as HTMLSelectElement).value));

  const topicSel = pane.querySelector("#tl-topic");
  const armTopic = () => {
    const r = pane.querySelector<HTMLInputElement>('input[name=tl-scope][value=topic]');
    if (r) r.checked = true;
  };
  topicSel?.addEventListener("click", armTopic);
  topicSel?.addEventListener("change", armTopic);

  pane.querySelector("#tl-backup")!.addEventListener("click", async () => {
    const out = pane.querySelector<HTMLElement>("#tl-backup-msg")!;
    out.innerHTML = sheetProgress(COPY.ui.sheet.preparing);
    try {
      const res: any = await api.activate(cfg.owner);
      const body = JSON.stringify(res.pack?.json ?? res, null, 2);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([body], { type: "application/json" }));
      a.download = "vinc-backup.json";
      a.click();
      URL.revokeObjectURL(a.href);
      out.innerHTML = `<p>${esc(COPY.packs.success(res.episode_count ?? 0))}</p>`;
    } catch {
      out.innerHTML = `<div class="error-banner">${esc(COPY.packs.error)}</div>`;
    }
  });

  const shareOpts = sameSpace ? {} : {
    from: { team: src || null }, into: { team: cfg.team },
    intoLabel: cfg.team ? teams.find((t) => t.id === cfg.team)?.name : S.spacePersonal,
  };

  sheet.foot.innerHTML = sheetActions(
    { id: "tl-go", label: COPY.ui.sheet.save }, { id: "tl-cancel", label: COPY.ui.common.cancel });
  sheet.foot.querySelector("#tl-cancel")!.addEventListener("click", sheet.close);
  const go = sheet.foot.querySelector<HTMLButtonElement>("#tl-go")!;

  const preview = pane.querySelector<HTMLElement>("#tl-preview")!;
  const { renderSharePreview, sendSharePick } = await import("./sheets");
  let collect: (() => ReturnType<Awaited<ReturnType<typeof renderSharePreview>>>) | null = null;
  let version = 0;
  const scopeNow = () => {
    const pick = pane.querySelector<HTMLInputElement>("input[name=tl-scope]:checked")?.value;
    const topic = pane.querySelector<HTMLSelectElement>("#tl-topic")?.value;
    return { pick, scope: pick === "topic" && topic ? { domain: topic } : {} };
  };
  const refresh = async () => {
    const mine = ++version;
    collect = null;
    const { pick, scope } = scopeNow();
    if (pick === "here") { preview.innerHTML = ""; go.disabled = false; return; }
    go.disabled = true;
    preview.innerHTML = sheetProgress(COPY.ui.sheet.preparing);
    try {
      const c = await renderSharePreview(preview, scope, shareOpts, (any) => { if (mine === version) go.disabled = !any; });
      if (mine === version && pane.isConnected) collect = c;
    } catch {
      if (mine === version) preview.innerHTML = `<div class="error-banner">${esc(COPY.packs.error)}</div>`;
    }
  };
  pane.querySelectorAll<HTMLInputElement>("input[name=tl-scope]").forEach((r) =>
    r.addEventListener("change", () => void refresh()));
  topicSel?.addEventListener("change", () => void refresh());
  void refresh();

  go.addEventListener("click", () => {
    const { pick } = scopeNow();
    if (pick === "here") { sheet.close(); here?.share(); return; }
    const chosen = collect?.();
    if (!chosen) return;
    sheet.close();
    sendSharePick(chosen, shareOpts);
  });
}
