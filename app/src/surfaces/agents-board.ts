import { api, cfg, isCommunitySpace } from "../api";
import { COPY } from "../copy";
import { esc } from "../components";
import { buildAgentRoster, type AgentRole } from "../agent-roster";
import { openAgentCreate } from "../agent-create";
import { loaderRows } from "../vinc-loaders.js";
import { mountAgentWrites } from "../agent-writes";
import { loadAgentMap, pickInAgentMap, updateAgentMap, type MapData } from "./agent-map";
import { agentPickKind } from "../agent-deeplink";

let offChanged: (() => void) | null = null;

export async function renderAgentsBoard(el: HTMLElement, live: () => boolean, pick = ""): Promise<void> {
  const H = COPY.ui.home;
  offChanged?.();
  offChanged = null;
  const pickKind = agentPickKind(pick);
  if (pickKind) pickInAgentMap(pickKind, pick);
  if (!el.querySelector(".agents-board")) {
    el.innerHTML = `<div class="home agents agents-board"><div class="home-read">${loaderRows(COPY.ui.common.loading, { count: 6 })}</div></div>`;
  }
  let lastPaint = 0;
  const paint = async () => {
    lastPaint = Date.now();
    let roles: AgentRole[];
    try { roles = buildAgentRoster(await api.roleRoster(cfg.owner)); } catch {
      if (!live()) return;
      el.innerHTML = `<div class="home agents agents-board"><p class="hint">${esc(H.agentsLoadFail)}</p>
        <button class="btn btn-quiet" type="button" id="agents-retry">${esc(H.retry)}</button></div>`;
      el.querySelector("#agents-retry")?.addEventListener("click", () => void paint());
      return;
    }
    if (!live()) return;
    let map: MapData | null = null;
    try { map = roles.length ? await loadAgentMap(roles) : null; } catch { map = null; }
    if (!live()) return;
    if (map) { updateAgentMap(el, map); writes(el); }
    else empty(el);
  };
  const off = () => window.removeEventListener("vinc:agents-changed", onChanged);
  const onChanged = () => { if (!live()) { off(); return; } if (Date.now() - lastPaint > 1500) void paint(); };
  window.addEventListener("vinc:agents-changed", onChanged);
  offChanged = off;
  await paint();
}

function writes(el: HTMLElement): void {
  const board = el.querySelector<HTMLElement>(".agent-map");
  if (!board || board.querySelector("#agent-writes")) return;
  const box = document.createElement("section");
  box.className = "agent-writes";
  box.id = "agent-writes";
  board.appendChild(box);
  void mountAgentWrites(box, () => box.isConnected);
}

function empty(el: HTMLElement): void {
  const H = COPY.ui.home, M = COPY.ui.agentMap;
  const readOnly = isCommunitySpace(cfg.team);
  el.innerHTML = `<div class="home agents agents-board agent-map agents-empty">
    <header class="home-head"><h1>${esc(M.title)}</h1></header>
    <div class="home-empty"><p>${esc(H.agentsEmpty)}</p>
      ${readOnly ? "" : `<div class="home-acts"><button class="btn btn-primary" type="button" data-act="add-agent">${esc(M.addAgent)}</button></div>`}</div>
  </div>`;
  el.querySelector('[data-act="add-agent"]')?.addEventListener("click", () => openAgentCreate());
}
