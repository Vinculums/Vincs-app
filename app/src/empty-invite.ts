import { api, cfg, logError } from "./api";
import { COPY } from "./copy";

export function emptyInviteHtml(lead: string, opts: { scoped?: boolean } = {}): string {
  const c = COPY.emptyInvite;
  return `
    <div class="empty empty-invite" data-invite${opts.scoped ? " data-scoped" : ""}>
      <p class="ei-lead">${lead}</p>
      <p class="hint ei-drop">${c.dropHint}</p>
      <div class="ei-actions">
        ${opts.scoped ? `<button class="btn btn-primary" data-ei-all>${c.seeAllCta}</button>` : ""}
        <button class="btn${opts.scoped ? "" : " btn-primary"}" data-ei-pick>${c.pickCta}</button>
        <button class="btn" data-ei-new>${c.newNodeCta}</button>
      </div>
    </div>`;
}

export function wireEmptyInvite(root: ParentNode, onDone?: (nodeId?: string) => void) {
  const box = root.querySelector<HTMLElement>("[data-invite]");
  if (!box) return;

  if (!box.hasAttribute("data-scoped")) {
    void Promise.all([api.docList(cfg.owner), api.navTree(cfg.owner)]).then(([r, t]) => {
      const docs = r.count ?? (r.docs || []).length;
      const nodes = Object.values(t.counts?.kinds || {}).reduce((a, b) => a + b, 0);
      if (!docs || nodes) return;
      const lead = box.querySelector(".ei-lead");
      if (lead) lead.textContent = COPY.emptyInvite.leadDocsNoNodes;
      box.querySelector(".ei-actions")?.insertAdjacentHTML("beforeend",
        `<a class="btn" href="#records">${COPY.emptyInvite.seeDocsCta}</a>`);
    }).catch((e) => logError("empty-invite.docs", e));
  }

  box.querySelector("[data-ei-pick]")?.addEventListener("click", async () => {
    const { pickAndImport } = await import("./sheets");
    pickAndImport(() => onDone?.());
  });
  box.querySelector("[data-ei-new]")?.addEventListener("click", () => {
    void openNewNodeSheet((id) => onDone?.(id));
  });

  box.addEventListener("dragover", (e) => { e.preventDefault(); box.classList.add("drag"); });
  box.addEventListener("dragleave", () => box.classList.remove("drag"));
  box.addEventListener("drop", async (e) => {
    e.preventDefault();
    box.classList.remove("drag");
    const files = Array.from(e.dataTransfer?.files || []);
    if (!files.length) return;
    const { openImportFiles } = await import("./sheets");
    await openImportFiles(files, { onDone: () => onDone?.() });
  });
}

async function openNewNodeSheet(onCreated?: (id: string) => void) {
  const { startNewNode } = await import("./authoring");
  const made = await startNewNode();
  if (made) onCreated?.(made.id);
}
