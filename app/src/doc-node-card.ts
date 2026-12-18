import { api, cfg, type NodeContext } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { docMirrorId } from "./doc-graph";

const MIRROR = "concept:doc.";

export const docOfMirror = (id: string): string => id.startsWith(MIRROR) ? id.slice(MIRROR.length) : "";

export const nodeDetailHash = (id: string): string => `#view/trace/${encodeURIComponent(id)}`;

export function docGraphHash(docId: string, primary?: string): string {
  return primary
    ? `#view/read/${encodeURIComponent(primary)}/${encodeURIComponent(docId)}`
    : nodeDetailHash(docMirrorId(docId));
}

export function openDocActHTML(id: string): string {
  return docOfMirror(id)
    ? `<button class="btn" type="button" id="nd-open-doc" data-open-doc="${esc(docOfMirror(id))}">${
      esc(COPY.ui.viewx.openDocument)}</button>`
    : "";
}

export const kindLabel = (kind: string, id: string): string =>
  docOfMirror(id) ? COPY.ui.compass.kinds.doc : COPY.author.kinds[kind] || kind;

export type NodeCardOpts = {
  canEdit: boolean;
  domain?: string;
  onClose?: () => void;
};

export async function openNodeCard(box: HTMLElement, id: string, opts: NodeCardOpts): Promise<void> {
  const H = COPY.ui.home;
  const token = String(Number(box.dataset.card || "0") + 1);
  box.dataset.card = token;
  box.dataset.node = id;
  box.hidden = false;
  const head = (title: string, kind: string) => `<div class="ha-node-head">
      <h2 class="ha-h">${esc(H.nodeCard)}</h2>
      <button class="rail-x ha-node-x" type="button" data-node-close aria-label="${esc(H.nodeCardClose)}">${
        esc(H.nodeCardClose)}</button>
    </div>
    <p class="ha-node-title">${esc(title)}</p>
    ${kind ? `<p class="hint ha-node-kind">${esc(kind)}</p>` : ""}`;
  const foot = `<a class="ha-link ha-node-full" href="${esc(nodeDetailHash(id))}">${esc(H.nodeCardFull)}</a>`;
  const wire = () => box.querySelector("[data-node-close]")?.addEventListener("click", () => {
    box.hidden = true;
    box.innerHTML = "";
    box.removeAttribute("data-node");
    opts.onClose?.();
  });
  box.innerHTML = head(id.replace(/^[a-z]+:/, ""), "") + foot;
  wire();
  const ctx: NodeContext | null = await api.nodeContext(cfg.owner, id, 1, { team: cfg.team || null })
    .catch(() => null);
  if (box.dataset.card !== token) return;
  if (!ctx?.executed || ctx.found === false) {
    box.innerHTML = head(id.replace(/^[a-z]+:/, ""), "")
      + `<p class="hint">${esc(H.nodeCardFail)}</p>` + foot;
    wire();
    return;
  }
  const kind = ctx.node_kind || "";
  box.innerHTML = head(ctx.title || id, kindLabel(kind, id))
    + (ctx.one_liner ? `<p class="ha-node-line">${esc(ctx.one_liner)}</p>` : "")
    + `<div class="ha-node-basics"></div>` + foot;
  wire();
  const basics = box.querySelector<HTMLElement>(".ha-node-basics")!;
  const { drawBasics } = await import("./node-basics");
  if (box.dataset.card !== token) return;
  await drawBasics(basics, id, { ...ctx, domain: opts.domain }, () => void openNodeCard(box, id, opts),
    opts.canEdit);
}
