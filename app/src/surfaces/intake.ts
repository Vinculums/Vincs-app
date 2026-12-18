import { COPY } from "../copy";
import { docTitle } from "../doc-title";
import { esc, header } from "../components";
import { icon, stateDot } from "../icons";
import { api, cfg, logError, sidecarDiag, remote, teamsApi, WEB, shellInvoke, storage } from "../api";
import {
  buildGraphSchemaSample, buildMirrorNodes, chunkGraphImportWithStats, chunkGraphPlanWithStats,
  chunkMarkdownMirror, IMPORT_CHUNK_BYTES, jsonBytes, mergeGraphPlans, ORIGIN_PREFIX,
  parseBrowserFolder, planMarkdownEdges, RELATION_ACTIONS, TARGET_KINDS,
  type BrowserFile, type GraphMapping, type SourceGraphJSON, type VaultJSON,
} from "../folder-import";
import { offerExtraction } from "../extract-list";
import { mountExtractTies } from "../import-ties-view";
import samplePack from "../sample-pack.json";

const USER_OWNER = "tenant:local";

export function renderIntake(el: HTMLElement,
                             opts?: { withHeader?: boolean; withNewDoc?: boolean;
                                      files?: File[] }) {
  const ui = COPY.ui.intakeUi;
  const remoteTarget = remote();
  const teamTarget = remoteTarget ? cfg.team : "";
  let destination = !remoteTarget ? ui.destinationLocal
    : teamTarget ? ui.destinationTeam(ui.selectedTeam) : ui.destinationPersonal;
  const destinationLine = (kind = "dz-sov") =>
    `<p class="hint ${kind} import-destination" data-team="${esc(teamTarget)}">${esc(destination)}</p>`;
  const chrome = opts?.withHeader === false ? "" : header("ingest", "Intake", COPY.ui.meta.intake);
  const newDoc = opts?.withNewDoc === false ? "" :
    `<button class="btn" id="new-doc">${COPY.ui.viewx.edNew}</button>`;

  function showIdle() {
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <div class="dropzone" id="drop" role="button" tabindex="0">
          <span class="dz-mark">${icon("recall", 34)}</span>
          <h2>${COPY.intake.idleTitle}</h2>
          <p class="dz-body">${COPY.intake.idleBody}</p>
          ${destinationLine()}
          <div class="dz-actions">
            <button class="btn btn-primary" id="pick">${COPY.intake.idleCta}</button>
            <button class="btn" id="pick-folder">${esc(ui.pickFolder)}</button>
            ${newDoc}
            ${remote() ? "" : `<button class="btn" id="try-sample">${ui.trySample}</button>`}
          </div>
        </div>
        ${WEB ? "" : `
        <div class="mcp-note">
          <h3>${ui.mcpTitle}</h3>
          <p>${ui.mcpBody}</p>
        </div>`}
      </div>
      <input type="file" id="file-input" multiple hidden
             accept=".vincpack,.json,.md,.markdown,.txt,.rst,.pdf,application/json,text/markdown,text/plain,application/pdf" />
      <input type="file" id="folder-input" webkitdirectory multiple hidden />
    `;
    const drop = el.querySelector<HTMLElement>("#drop")!;
    const input = el.querySelector<HTMLInputElement>("#file-input")!;
    const folderInput = el.querySelector<HTMLInputElement>("#folder-input")!;
    const openPicker = () => input.click();

    el.querySelector("#pick")!.addEventListener("click", openPicker);
    el.querySelector("#pick-folder")!.addEventListener("click", () => {
      void chooseFolder(folderInput);
    });
    el.querySelector("#new-doc")?.addEventListener("click", async () => {
      const { openDocSheet } = await import("../doc-editor");
      await openDocSheet({ owner: USER_OWNER });
    });
    drop.addEventListener("click", (e) => {
      if ((e.target as HTMLElement).closest("button")) return;
      openPicker();
    });
    drop.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openPicker(); }
    });
    input.addEventListener("change", () => {
      if (input.files && input.files.length) void reviewFiles(Array.from(input.files));
      input.value = "";
    });
    folderInput.addEventListener("change", () => {
      if (folderInput.files && folderInput.files.length) {
        void previewBrowserFolder(Array.from(folderInput.files) as BrowserFile[]);
      }
      folderInput.value = "";
    });

    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      const files = e.dataTransfer?.files;
      if (files && files.length) void reviewFiles(Array.from(files));
    });

    el.querySelector("#try-sample")?.addEventListener("click", trySample);
  }

  type FolderSession =
    | { origin: "desktop"; path: string; mode: "graph" | "markdown"; preview: any; mapping?: GraphMapping }
    | { origin: "browser"; mode: "graph"; source: SourceGraphJSON; preview: any; mapping: GraphMapping }
    | {
      origin: "browser";
      mode: "markdown";
      vault: VaultJSON;
      existing: Map<string, { doc_id: string; title: string; origin?: string; content_hash?: string }>;
      preview: any;
    };

  async function chooseFolder(folderInput: HTMLInputElement) {
    if (!WEB && !remote()) {
      const invoke = await shellInvoke();
      if (invoke) {
        const got = await invoke<string | string[] | null>("plugin:dialog|open", {
          options: { directory: true, multiple: false },
        }).catch(() => null);
        const picked = Array.isArray(got) ? got[0] ?? null : got;
        if (picked) await previewDesktopFolder(picked);
        return;
      }
    }
    folderInput.click();
  }

  function showFolderLoading(label: string) {
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <section class="proc-panel proc-slim">
          <div class="proc-head">
            <h2>${esc(label)}</h2>
            ${destinationLine("proc-meta")}
          </div>
        </section>
      </div>`;
  }

  async function previewDesktopFolder(path: string, mapping?: GraphMapping, mode: "auto" | "graph" | "markdown" = "auto") {
    showFolderLoading(ui.folderReading);
    try {
      const prev = await api.importFolderPreview({
        path,
        mode,
        ...(mapping ? { mapping } : {}),
        owner: USER_OWNER,
      });
      if (!prev?.executed) throw new Error(prev?.error || "preview failed");
      const resolvedMode: "graph" | "markdown" = prev.mode === "markdown" ? "markdown" : "graph";
      const clonedMapping: GraphMapping | undefined = resolvedMode === "graph"
        ? JSON.parse(JSON.stringify(prev.mapping || prev.draft_mapping))
        : undefined;
      showFolderPreview({ origin: "desktop", path, mode: resolvedMode, preview: prev, mapping: clonedMapping });
    } catch (e: any) {
      showError(path, e);
    }
  }

  async function fetchExistingMarkdownDocs(
    owner: string,
  ): Promise<Map<string, { doc_id: string; title: string; origin?: string; content_hash?: string }>> {
    const found = new Map<string, { doc_id: string; title: string; origin?: string; content_hash?: string }>();
    let cursor: string | undefined;
    try {
      for (;;) {
        const page = await api.docListPage(owner, { detail: "full", limit: 200, cursor });
        for (const doc of page?.docs || []) {
          const orig = String(doc.origin || "");
          if (orig.startsWith(ORIGIN_PREFIX)) {
            const rel = orig.slice(ORIGIN_PREFIX.length);
            if (!found.has(rel)) found.set(rel, doc);
          }
        }
        if (!page?.has_more || !page.next_cursor) break;
        cursor = page.next_cursor;
      }
    } catch (e) { logError("intake.existing", e); }
    return found;
  }

  function markdownNotePayloadBytes(note: { text: string; title: string; origin: string }, existingOrigin?: string): number {
    return jsonBytes({
      owner: USER_OWNER,
      text: note.text,
      title: note.title,
      origin: existingOrigin || note.origin,
    });
  }

  function buildMarkdownPreview(
    vault: VaultJSON,
    existing: Map<string, { doc_id: string; title: string; origin?: string; content_hash?: string }>,
  ) {
    let unchanged = 0;
    let wouldWrite = 0;
    const tooLarge: Array<{ path: string; reason: string }> = [];
    const fullIds: Record<string, string> = {};
    for (const [rel, doc] of existing.entries()) fullIds[rel] = doc.doc_id;
    for (const note of vault.notes) {
      const doc = existing.get(note.rel);
      if (markdownNotePayloadBytes(note, doc?.origin) > IMPORT_CHUNK_BYTES) {
        tooLarge.push({ path: note.rel, reason: "exceeds 3 MiB limit" });
        continue;
      }
      if (doc && doc.content_hash === note.content_hash && String(doc.title || "") === note.title) unchanged++;
      else wouldWrite++;
      if (!fullIds[note.rel]) fullIds[note.rel] = note.rel;
    }
    const { edges } = planMarkdownEdges(vault, fullIds);
    return {
      executed: true,
      mode: "markdown",
      folder: vault.namespace,
      notes: {
        found: vault.notes.length + vault.skipped.length,
        would_write: wouldWrite,
        unchanged,
        skipped: [...vault.skipped, ...tooLarge],
        too_large: tooLarge.map((x) => x.path),
      },
      links: {
        occurrences: vault.occurrences,
        resolved_pairs: vault.pairs.length,
        dangling: vault.dangling,
        embeds: vault.embeds,
        dataview_blocks: vault.notes.filter((n) => n.dataview > 0).map((n) => ({ path: n.rel, blocks: n.dataview })),
      },
      edges: { planned: edges.length },
      warning: ui.folderMirrorWarn,
    };
  }

  async function planBrowserGraph(source: SourceGraphJSON, mapping?: GraphMapping): Promise<any> {
    const namespace = mapping?.namespace || source.namespace;
    const fullBody: any = {
      action: "plan",
      source,
      namespace,
      owner: USER_OWNER,
      ...(mapping ? { mapping } : {}),
    };
    if (jsonBytes(fullBody) <= IMPORT_CHUNK_BYTES) {
      const res = await api.importGraph(fullBody);
      if (!res?.executed) throw new Error(res?.error || "plan failed");
      return res;
    }
    let draftMapping: GraphMapping;
    let activeMapping: GraphMapping;
    if (mapping) {
      draftMapping = mapping;
      activeMapping = mapping;
    } else {
      const sampleRes = await api.importGraph({
        action: "plan",
        source: buildGraphSchemaSample(source),
        namespace,
        owner: USER_OWNER,
      });
      if (!sampleRes?.executed) throw new Error(sampleRes?.error || "plan failed");
      draftMapping = sampleRes.draft_mapping || sampleRes.mapping;
      activeMapping = sampleRes.mapping || draftMapping;
    }
    const { chunks, tooBig, skippedIds } = chunkGraphPlanWithStats(source, activeMapping, IMPORT_CHUNK_BYTES);
    const results: Array<Record<string, any>> = [];
    for (const ch of chunks) {
      const res = await api.importGraph({ ...ch.body, owner: USER_OWNER });
      if (!res?.executed) throw new Error(res?.error || "plan chunk failed");
      results.push(res);
    }
    return mergeGraphPlans(results, source, draftMapping, activeMapping, tooBig, skippedIds);
  }

  async function previewBrowserFolder(files: BrowserFile[]) {
    showFolderLoading(ui.folderReading);
    try {
      const parsed = await parseBrowserFolder(files, "auto");
      if (parsed.mode === "graph") {
        const prev = await planBrowserGraph(parsed.source);
        const cloned: GraphMapping = JSON.parse(JSON.stringify(prev.mapping || prev.draft_mapping));
        showFolderPreview({ origin: "browser", mode: "graph", source: parsed.source, preview: prev, mapping: cloned });
      } else {
        const existing = await fetchExistingMarkdownDocs(USER_OWNER);
        const prev = buildMarkdownPreview(parsed.vault, existing);
        showFolderPreview({ origin: "browser", mode: "markdown", vault: parsed.vault, existing, preview: prev });
      }
    } catch (e: any) {
      showError("folder", e);
    }
  }

  function renderGraphMappingEditor(mapping: GraphMapping, counts: any): string {
    const typeCounts = counts?.nodes_by_type || {};
    const relCounts = counts?.edges_by_type || {};
    const typeRows = Object.entries(mapping.types || {}).map(([stype, spec]) => {
      const optsHtml = TARGET_KINDS.map((k) =>
        `<option value="${esc(k)}"${spec.target === k ? " selected" : ""}>${esc(k)}</option>`).join("");
      return `
        <div class="folder-map-row">
          <span>${esc(stype)}</span>
          <span class="hint">${esc(String(typeCounts[stype] ?? 0))}</span>
          <select data-map-type="${esc(stype)}" aria-label="${esc(ui.folderTargetKind)}">${optsHtml}</select>
        </div>`;
    }).join("");
    const relRows = Object.entries(mapping.relations || {}).map(([rtype, spec]) => {
      const optsHtml = RELATION_ACTIONS.map((a) =>
        `<option value="${esc(a)}"${spec.action === a ? " selected" : ""}>${esc(a)}</option>`).join("");
      return `
        <div class="folder-map-row">
          <span>${esc(rtype)}</span>
          <span class="hint">${esc(String(relCounts[rtype] ?? 0))}</span>
          <select data-map-rel="${esc(rtype)}" aria-label="${esc(ui.folderRelAction)}">${optsHtml}</select>
        </div>`;
    }).join("");
    return `
      ${typeRows ? `<div class="folder-map-section"><h3>${esc(ui.folderTypesTitle)}</h3><div class="folder-map-table">${typeRows}</div></div>` : ""}
      ${relRows ? `<div class="folder-map-section"><h3>${esc(ui.folderRelsTitle)}</h3><div class="folder-map-table">${relRows}</div></div>` : ""}
    `;
  }

  function folderIssuesHtml(mode: "graph" | "markdown", prev: any): string {
    const items: string[] = [];
    if (mode === "graph") {
      for (const ref of (prev.refused_edges || []).slice(0, 10)) {
        items.push(`${ref.from} -> ${ref.to} (${ref.source_type}): ${ref.reason} (${ref.remedy || ""})`);
      }
      for (const [kind, fields] of Object.entries<string[]>(prev.dropped_fields || {})) {
        if (fields.length) items.push(`${kind}: ${fields.join(", ")}`);
      }
      if ((prev.duplicates || []).length) items.push(ui.folderDuplicates(prev.duplicates.length));
      if ((prev.dangling_edges || []).length) items.push(ui.folderDangling(prev.dangling_edges.length));
      if ((prev.skipped_files || []).length) items.push(ui.folderSkippedFiles(prev.skipped_files.length));
      if ((prev.skipped_oversized || []).length) {
        items.push(ui.someFailed((prev.skipped_oversized as string[]).slice(0, 10).join(", ")));
      }
    } else {
      const skippedNotes = (prev.notes?.skipped || []) as Array<{ path: string; reason: string }>;
      if (skippedNotes.length) {
        items.push(ui.folderSkippedFiles(skippedNotes.length));
        for (const s of skippedNotes.slice(0, 10)) items.push(`${s.path} (${s.reason})`);
      }
      if ((prev.links?.dangling || []).length) items.push(ui.folderDangling(prev.links.dangling.length));
    }
    if (!items.length) return "";
    return `
      <div class="folder-map-section">
        <h3>${esc(ui.folderDropped)}</h3>
        <ul class="folder-issues">${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      </div>`;
  }

  function showFolderPreview(session: FolderSession) {
    const prev = session.preview;
    const isGraph = session.mode === "graph";
    const folderLabel = session.origin === "desktop" ? session.path : (prev.folder || prev.namespace || "");
    const summaryText = isGraph
      ? ui.folderCountsGraph(Number(prev.counts?.nodes_planned ?? 0), Number(prev.counts?.edges_planned ?? 0))
      : ui.folderCountsMd(Number(prev.notes?.would_write ?? 0), Number(prev.notes?.unchanged ?? 0),
        Number(prev.edges?.planned ?? 0));
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <section class="folder-preview">
          <div class="folder-head">
            <h2>${esc(ui.folderPreviewTitle)}</h2>
            <span class="folder-badge">${esc(isGraph ? ui.folderModeGraph : ui.folderModeMarkdown)}</span>
          </div>
          <p class="hint">${esc(folderLabel)}</p>
          ${destinationLine("proc-meta")}
          <p class="folder-summary">${esc(summaryText)}</p>
          ${isGraph && session.mapping ? renderGraphMappingEditor(session.mapping, prev.counts) : ""}
          ${folderIssuesHtml(session.mode, prev)}
          ${!isGraph ? `<p class="folder-warn">${esc(ui.folderMirrorWarn)}</p>` : ""}
          <div class="folder-actions">
            <button class="btn" id="folder-cancel">${esc(ui.folderCancel)}</button>
            ${isGraph ? `<button class="btn" id="folder-repreview">${esc(ui.folderRepreview)}</button>` : ""}
            <button class="btn btn-primary" id="folder-apply">${esc(ui.folderApply)}</button>
          </div>
        </section>
      </div>`;

    if (isGraph && session.mapping) {
      const mapping = session.mapping;
      el.querySelectorAll<HTMLSelectElement>("select[data-map-type]").forEach((sel) => {
        sel.addEventListener("change", () => {
          const stype = sel.dataset.mapType;
          if (stype && mapping.types[stype]) mapping.types[stype]!.target = sel.value;
        });
      });
      el.querySelectorAll<HTMLSelectElement>("select[data-map-rel]").forEach((sel) => {
        sel.addEventListener("change", () => {
          const rtype = sel.dataset.mapRel;
          if (rtype && mapping.relations[rtype]) mapping.relations[rtype]!.action = sel.value;
        });
      });
      el.querySelector("#folder-repreview")?.addEventListener("click", () => {
        if (session.origin === "desktop") {
          void previewDesktopFolder(session.path, mapping, "graph");
        } else {
          showFolderLoading(ui.folderReading);
          void planBrowserGraph(session.source, mapping).then((nextPrev) => {
            const nextMap: GraphMapping = JSON.parse(JSON.stringify(nextPrev.mapping || mapping));
            showFolderPreview({ origin: "browser", mode: "graph", source: session.source, preview: nextPrev, mapping: nextMap });
          }).catch((e) => showError(session.source.namespace, e));
        }
      });
    }
    el.querySelector("#folder-cancel")!.addEventListener("click", showIdle);
    el.querySelector("#folder-apply")!.addEventListener("click", () => {
      void applyFolderSession(session);
    });
  }

  function showFolderProgressView(phase: string, done: number, total: number) {
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <section class="proc-panel">
          <div class="proc-head">
            <h2>${esc(ui.importing)}</h2>
            <p class="hint proc-meta" id="folder-progress-meta">${esc(ui.folderProgress(phase, done, total))}</p>
            ${destinationLine("proc-meta")}
          </div>
          <div class="proc-rows">
            <div class="proc-row" data-state="active">
              <span class="proc-mark">${stateDot("half", 16)}</span>
              <span class="proc-name" id="folder-progress-phase">${esc(phase)}</span>
              <span class="proc-bar"><i id="folder-progress-bar"></i></span>
              <span class="proc-status" id="folder-progress-count">${esc(`${done} / ${total}`)}</span>
            </div>
          </div>
        </section>
      </div>`;
  }

  function updateFolderProgress(phase: string, done: number, total: number) {
    const meta = el.querySelector<HTMLElement>("#folder-progress-meta");
    const phaseEl = el.querySelector<HTMLElement>("#folder-progress-phase");
    const countEl = el.querySelector<HTMLElement>("#folder-progress-count");
    const bar = el.querySelector<HTMLElement>("#folder-progress-bar");
    if (meta) meta.textContent = ui.folderProgress(phase, done, total);
    if (phaseEl) phaseEl.textContent = phase;
    if (countEl) countEl.textContent = `${done} / ${total}`;
    if (bar && total > 0) bar.style.transform = `scaleX(${Math.min(1, done / total)})`;
  }

  function showFolderSuccess(summary: string, skippedItems: string[] = []) {
    cfg.owner = USER_OWNER;
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <div class="success-stage">
          <span class="success-check">${icon("check", 30)}</span>
          <h2>${esc(summary)}</h2>
          <p class="hint success-body">${esc(ui.successBody)}</p>
          ${skippedItems.length ? `<p class="hint success-failed">${esc(ui.someFailed(skippedItems.join(", ")))}</p>` : ""}
          <div class="concept-chips" id="concept-chips" hidden></div>
          <div class="success-actions">
            <a class="btn btn-primary" href="#view">${COPY.intake.successCta}</a>
            <button class="btn" id="add-more">${esc(ui.addMore)}</button>
          </div>
        </div>
      </div>`;
    el.querySelector("#add-more")!.addEventListener("click", showIdle);
    void loadConceptChips();
  }

  function showFolderStopped(session: FolderSession, reason: string) {
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <div class="success-stage">
          <div class="error-banner">${esc(ui.folderStopped(reason))}</div>
          <div class="success-actions">
            <button class="btn btn-primary" id="folder-resume">${esc(ui.folderResume)}</button>
            <button class="btn" id="folder-back">${esc(ui.folderCancel)}</button>
          </div>
        </div>
      </div>`;
    el.querySelector("#folder-resume")!.addEventListener("click", () => {
      void applyFolderSession(session);
    });
    el.querySelector("#folder-back")!.addEventListener("click", showIdle);
  }

  async function applyFolderSession(session: FolderSession) {
    if (session.origin === "desktop") {
      showFolderProgressView("queued", 0, 1);
      try {
        const submitted = await api.importFolderApply({
          path: session.path,
          mode: session.mode,
          ...(session.mapping ? { mapping: session.mapping } : {}),
          owner: USER_OWNER,
        });
        const jobId = String(submitted?.job_id || "");
        if (!jobId) throw new Error(submitted?.error || "failed to submit folder import");
        for (;;) {
          const snap = await storage.job(jobId);
          if (snap?.progress) {
            updateFolderProgress(
              String(snap.progress.phase || "working"),
              Number(snap.progress.done || 0),
              Number(snap.progress.total || 1),
            );
          }
          if (snap?.status === "done") {
            const res = snap.result || {};
            if (res.stopped) {
              showFolderStopped(session, String(res.stopped.message || res.stopped.reason || "stopped"));
              return;
            }
            if (session.mode === "graph") {
              showFolderSuccess(ui.folderImportedGraph(
                Number(res.nodes?.created || 0),
                Number(res.nodes?.matched || 0),
                Number(res.edges?.created || 0),
              ));
            } else {
              showFolderSuccess(ui.folderImportedMd(
                Number(res.notes?.written || 0),
                Number(res.notes?.unchanged || 0),
                Number(res.edges?.created || 0),
              ));
            }
            return;
          }
          if (snap?.status === "error") {
            throw new Error(String(snap.error || "folder import job failed"));
          }
          await new Promise((r) => setTimeout(r, 40));
        }
      } catch (e: any) {
        showFolderStopped(session, String(e?.message || e || "error"));
      }
      return;
    }

    if (session.mode === "graph") {
      const { chunks, skippedIds } = chunkGraphImportWithStats(session.source, session.mapping, IMPORT_CHUNK_BYTES);
      showFolderProgressView(chunks[0]?.phase || "nodes", 0, Math.max(1, chunks.length));
      let created = 0;
      let matched = 0;
      let edgesCreated = 0;
      try {
        for (let i = 0; i < chunks.length; i++) {
          const ch = chunks[i]!;
          const res = await api.importGraph({ ...ch.body, owner: USER_OWNER });
          if (!res?.executed) throw new Error(String(res?.error || "graph chunk failed"));
          created += Number(res.merged?.nodes?.created || 0);
          matched += Number(res.merged?.nodes?.matched || 0);
          edgesCreated += Number(res.merged?.edges?.created || 0);
          updateFolderProgress(ch.phase, i + 1, chunks.length);
        }
        showFolderSuccess(ui.folderImportedGraph(created, matched, edgesCreated), skippedIds);
      } catch (e: any) {
        showFolderStopped(session, String(e?.message || e || "error"));
      }
      return;
    }

    const existing = await fetchExistingMarkdownDocs(USER_OWNER);
    const docIds: Record<string, string> = {};
    for (const [rel, doc] of existing.entries()) docIds[rel] = doc.doc_id;
    const tooLargeNotes: string[] = [];
    const eligibleNotes = session.vault.notes.filter((n) => {
      const doc = existing.get(n.rel);
      if (markdownNotePayloadBytes(n, doc?.origin) > IMPORT_CHUNK_BYTES) {
        tooLargeNotes.push(n.rel);
        return false;
      }
      return true;
    });
    const todo = eligibleNotes.filter((n) => {
      const doc = existing.get(n.rel);
      return !(doc && doc.content_hash === n.content_hash && String(doc.title || "") === n.title);
    });
    let written = 0;
    let unchanged = eligibleNotes.length - todo.length;
    showFolderProgressView("notes", 0, Math.max(1, todo.length));
    try {
      for (let i = 0; i < todo.length; i++) {
        const note = todo[i]!;
        const doc = existing.get(note.rel);
        const res = await api.docPut(
          USER_OWNER,
          note.text,
          doc?.doc_id,
          note.title,
          undefined,
          doc?.origin || note.origin,
          note.topic || undefined,
        );
        if (!res?.executed) throw new Error(String(res?.error || "doc put failed"));
        if (res.doc_id) docIds[note.rel] = res.doc_id;
        if (res.skipped) unchanged++;
        else written++;
        updateFolderProgress("notes", i + 1, todo.length);
      }
      const { edges } = planMarkdownEdges(session.vault, docIds);
      const mNodes = buildMirrorNodes(session.vault, docIds);
      const mirrorChunks = chunkMarkdownMirror(mNodes, edges, IMPORT_CHUNK_BYTES);
      let edgesCreated = 0;
      for (let i = 0; i < mirrorChunks.length; i++) {
        const mc = mirrorChunks[i]!;
        const res = await api.ingestFragment({ owner: USER_OWNER, nodes: mc.nodes, edges: mc.edges });
        if (res?.executed === false) throw new Error(String(res?.error || "mirror ingest failed"));
        edgesCreated += Number(res?.merged?.edges?.created || 0);
        updateFolderProgress("edges", i + 1, mirrorChunks.length);
      }
      showFolderSuccess(ui.folderImportedMd(written, unchanged, edgesCreated), tooLargeNotes);
    } catch (e: any) {
      showFolderStopped(session, String(e?.message || e || "error"));
    }
  }

  async function reviewFiles(files: File[]) {
    const { openImportFiles } = await import("../sheets");
    await openImportFiles(files, {
      owner: USER_OWNER,
      extractOffer: false,
      onApplied: (r) => {
        cfg.owner = USER_OWNER;
        showSuccess({ files: r.okItems, nodes: r.nodes, edges: r.edges, conflicts: r.conflicts,
                      docs: r.docItems, docIds: r.docIds, docChanges: r.docChanges, failed: r.failed });
      },
    });
  }

  function showSuccess(r: { files: number; nodes: number; edges: number; conflicts: number;
                            docs: number; docIds: string[]; failed: string[];
                            docChanges: { added: number; refreshed: number; unchanged: number; saved: number } }) {
    const packs = r.files - r.docs;
    const summary = [
      packs > 0 ? ui.imported(packs, r.nodes, r.edges) : "",
      r.docs > 0 ? ui.importedDocs(r.docChanges.added, r.docChanges.refreshed,
        r.docChanges.unchanged, r.docChanges.saved) : "",
    ].filter(Boolean).join(" ");
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <div class="success-stage">
          <span class="success-check">${icon("check", 30)}</span>
          <h2>${summary}</h2>
          <p class="hint success-body">${ui.successBody}</p>
          ${r.failed.length ? `<p class="hint success-failed">${esc(ui.someFailed(r.failed.join(", ")))}</p>` : ""}
          ${r.conflicts ? `<p class="hint success-failed">${esc(COPY.ui.sheet.destSkippedIds(r.conflicts))}</p>` : ""}
          <div class="concept-chips" id="concept-chips" hidden></div>
          <div class="success-actions">
            <a class="btn btn-primary" href="#view">${COPY.intake.successCta}</a>
            <button class="btn" id="add-more">${ui.addMore}</button>
          </div>
          <div id="extract-offer"></div>
        </div>
      </div>
    `;
    el.querySelector("#add-more")!.addEventListener("click", showIdle);
    void loadConceptChips();
    if (r.docIds.length) void offerExtract(r.docIds);
  }

  async function offerExtract(docIds: string[]) {
    const box = el.querySelector<HTMLElement>("#extract-offer");
    if (!box) return;
    for (const docId of [...new Set(docIds)]) {
      const doc = await api.docGet(USER_OWNER, docId).catch(() => null);
      if (!el.contains(box)) return;
      if (!doc?.executed) continue;
      const section = document.createElement("section");
      const title = document.createElement("h3");
      title.textContent = docTitle(doc.title);
      const review = document.createElement("div");
      const ties = document.createElement("div");
      section.append(title, review, ties); box.append(section);
      await offerExtraction(review, {
        owner: USER_OWNER, docId, requireTopic: true,
        setTopic: async (topic) => {
          const fresh = await api.docGet(USER_OWNER, docId);
          if (!fresh.executed || !fresh.verified || fresh.text === undefined) return false;
          const saved = await api.docPut(USER_OWNER, fresh.text, docId, fresh.title,
            undefined, undefined, topic);
          return saved.executed;
        },
        onApplied: (res) => {
          if (!el.contains(box)) return;
          void loadConceptChips();
          mountExtractTies(ties, USER_OWNER, res);
        },
      });
      if (!review.childElementCount) section.remove();
    }
  }

  async function loadConceptChips() {
    const box = el.querySelector<HTMLElement>("#concept-chips");
    if (!box) return;
    try {
      const res: any = await api.domains(USER_OWNER);
      const rows: Array<{ domain: string; count?: number; n?: number }> =
        Array.isArray(res) ? res : (res?.domains || []);
      if (!rows.length) return;
      box.innerHTML = rows.slice(0, 3).map((d) => {
        const name = esc(String(d.domain ?? ""));
        const c = d.count ?? d.n;
        return `<span class="chip chip-static">${name}${c != null ? ` · ${c}` : ""}</span>`;
      }).join("");
      box.hidden = false;
    } catch (e) { logError("intake.domains", e); }
  }

  function showError(src: string, err: any, msg?: string | null) {
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <div class="success-stage">
          <div class="error-banner">${esc(msg || COPY.intake.error(src))}</div>
          ${msg ? "" : `<p class="hint diag">${ui.diag}: ${esc(String((err && err.message) || err))} · ${esc(sidecarDiag)}</p>`}
          <div class="success-actions">
            <button class="btn btn-primary" id="retry">${COPY.intake.idleCta}</button>
          </div>
        </div>
      </div>
    `;
    el.querySelector("#retry")!.addEventListener("click", showIdle);
  }

  async function trySample() {
    el.innerHTML = `
      ${chrome}
      <div class="intake-stage">
        <section class="proc-panel proc-slim">
          <div class="proc-head"><h2>${ui.importingSample}</h2></div>
        </section>
      </div>`;
    try {
      const res: any = await api.importPack(samplePack, "sample:demo", undefined, undefined, { mode: "add_new" });
      if (res.executed === false) throw new Error(res.error);
      cfg.owner = "sample:demo";
      el.innerHTML = `
        ${chrome}
        <div class="intake-stage">
          <div class="success-stage">
            <span class="success-check">${icon("check", 30)}</span>
            <h2>${ui.sampleLoaded}</h2>
            <div class="success-actions">
              <a class="btn btn-primary" href="#view">${COPY.intake.successCta}</a>
            </div>
          </div>
        </div>`;
    } catch (e: any) {
      showError("the sample pack", e);
    }
  }

  if (opts?.files?.length) void reviewFiles(opts.files);
  else showIdle();
  if (teamTarget) {
    void teamsApi.list().then((teams) => {
      if (!remote() || cfg.team !== teamTarget) return;
      const name = teams.find((t) => t.id === teamTarget)?.name;
      if (!name) return;
      destination = ui.destinationTeam(name);
      const line = el.querySelector<HTMLElement>(".import-destination");
      if (line?.dataset.team === teamTarget) line.textContent = destination;
    }).catch((e) => logError("intake.team-name", e));
  }
}

