import { api, canWriteHere, cfg, type NodeContext } from "../api";
import { COPY } from "../copy";
import { esc } from "../components";
import { kindLabel, openNodeCard } from "../doc-node-card";
import { hashFor } from "../nav-state";

const crumbs = (topic: string): string => {
  const H = COPY.ui.home;
  const parts = topic ? topic.split("/") : [];
  return `<nav class="home-crumbs" aria-label="${esc(H.metaTopic)}">
    <a class="home-crumb" href="#home">${esc(H.allTopics)}</a>
    ${parts.map((s, i) => `<span class="home-sep" aria-hidden="true">›</span><a class="home-crumb" href="${
      esc(hashFor("docs", { kind: "topic", topic: parts.slice(0, i + 1).join("/") }))}">${esc(s)}</a>`).join("")}
  </nav>`;
};

export async function renderNodePage(el: HTMLElement, id: string, live: () => boolean): Promise<void> {
  const H = COPY.ui.home;
  el.innerHTML = `<div class="home home-node"><p class="hint">${esc(COPY.ui.common.loading)}</p></div>`;
  const ctx: NodeContext | null = await api.nodeContext(cfg.owner, id, 1, { team: cfg.team || null }).catch(() => null);
  if (!live()) return;
  if (!ctx?.executed || ctx.found === false) {
    el.innerHTML = `<div class="home home-node">
      <p class="hint home-node-fail" role="alert">${esc(H.nodeMissing)}</p>
      <a class="home-back" href="#home">${esc(H.nodeBack)}</a>
    </div>`;
    return;
  }
  const topic = ctx.domain || "";
  el.innerHTML = `<div class="home home-node">
    ${crumbs(topic)}
    <header class="home-head">
      <div>
        <p class="hint home-node-kind">${esc(kindLabel(ctx.node_kind || "", id))}</p>
        <h1 class="home-node-title">${esc(ctx.title || id)}</h1>
      </div>
      <div class="home-acts">
        <button class="btn" type="button" data-act="graph">${esc(H.showInGraph)}</button>
      </div>
    </header>
    <div class="home-node-card"></div>
  </div>`;
  el.querySelector('[data-act="graph"]')?.addEventListener("click", () => {
    location.hash = hashFor("graph", { kind: "node", id, ...(topic ? { topic } : {}) } as never);
  });
  const canEdit = await canWriteHere().catch(() => false);
  if (!live()) return;
  await openNodeCard(el.querySelector<HTMLElement>(".home-node-card")!, id, { canEdit, domain: topic });
}
