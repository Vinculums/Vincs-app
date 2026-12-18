import { cfg, IN_SHELL, accountMode, isCommunitySpace } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { mcpUrl } from "./self-hosted";
import { connectMode, guideLinks, spaceMcpAddress } from "./connect-address";

export function connectPanelHtml(): string {
  const H = COPY.ui.home;
  const U = COPY.ui.settingsUi;
  const mode = connectMode(IN_SHELL, accountMode());
  const team = cfg.team;
  const readOnly = isCommunitySpace(team);
  const steps = mode === "local" ? H.connectLocalSteps : H.connectSteps;
  const address = spaceMcpAddress(mcpUrl(), team);
  const where = mode === "local"
    ? `<p class="hint cp-note">${esc(H.connectLocalNote)}</p>
       <div class="cp-row"><button class="btn btn-primary" type="button" data-cp-hosts>${esc(H.connectOpenHosts)}</button></div>`
    : `<p class="cp-label" id="cp-label">${esc(H.connectAddress)}</p>
       <div class="cp-row cp-addr">
         <code class="cp-url break-all" aria-labelledby="cp-label" data-cp-url>${esc(address)}</code>
         <button class="btn btn-primary" type="button" data-cp-copy>${esc(U.mcpRemoteCopyAct)}</button>
       </div>
       <p class="hint cp-state" role="status" aria-live="polite" data-cp-state></p>`;
  const guides = guideLinks(mode, team).map((g) =>
    `<li><a href="${esc(g.href)}" target="_blank" rel="noopener noreferrer" data-cp-guide>${esc(H.connectGuide[g.key])}</a></li>`).join("");
  return `<section class="home-empty connect-panel" data-connect-panel data-mode="${mode}" aria-labelledby="cp-title">
    <h2 class="cp-title" id="cp-title">${esc(H.connectTitle)}</h2>
    <p class="cp-lead">${esc(H.connectLead)}${readOnly ? "" : ` ${esc(H.connectTopBar)}`}</p>
    ${where}
    <ol class="cp-steps">${steps.map((t) => `<li>${esc(t)}</li>`).join("")}</ol>
    <p class="cp-label">${esc(H.connectGuides)}</p>
    <ul class="cp-guides">${guides}</ul>
  </section>`;
}

export function wireConnectPanel(root: ParentNode): void {
  const box = root.querySelector<HTMLElement>("[data-connect-panel]");
  if (!box) return;
  const U = COPY.ui.settingsUi;
  const state = box.querySelector<HTMLElement>("[data-cp-state]");
  box.querySelector("[data-cp-copy]")?.addEventListener("click", async () => {
    const url = box.querySelector("[data-cp-url]")?.textContent || "";
    let copied = true;
    try { await navigator.clipboard.writeText(url); } catch { copied = false; }
    if (state) state.textContent = copied ? U.mcpRemoteCopied : U.mcpRemoteCopyFail;
  });
  box.querySelector("[data-cp-hosts]")?.addEventListener("click", () => {
    void import("./surfaces/settings").then((m) => m.openSettings("apps"));
  });
  if (IN_SHELL) {
    box.querySelectorAll<HTMLAnchorElement>("[data-cp-guide]").forEach((a) => a.addEventListener("click", (e) => {
      e.preventDefault();
      void import("./account-connect").then((m) => m.openBrowser(a.href));
    }));
  }
}
