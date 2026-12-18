import { api, cfg, isCommunitySpace, isWriteConflict, messageOf, WEB } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { pageTop } from "./page-top";
import { AGENTS_BOARD } from "./lnb";
import { AGENT_ID_PREFIX, withoutPrefix } from "./agent-ids";
import { AGENT_TOPICS, buildAgentRoster, type AgentRole } from "./agent-roster";

export const CREATE_TIERS = ["orchestrate", "execute", "verify", "deliver", "knowledge"] as const;
export const CREATE_RUNGS = ["strongest", "strong", "fast", "cheapest"] as const;
export const FALLBACK_RUNG = "strong";
export const REQUIRED_GATES = [
  { id: "person_only", check: { type: "person_only" }, on_fail: "interrupt" },
  { id: "side_effect_evidence", check: { type: "side_effect_evidence" }, on_fail: "block" },
  { id: "handoff_manifest", check: { type: "handoff_manifest" }, on_fail: "block" },
] as const;

export type AgentDraft = { name: string; mission: string; tier: string; rung: string; team?: string; why?: string; inheritsFrom?: string };

export function agentSlug(name: string): string {
  return name.normalize("NFKD").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48)
    .replace(/-+$/, "");
}

export function agentIdFor(name: string, taken: Set<string>, stamp = Date.now().toString(36)): string {
  const base = agentSlug(name) || `agent-${stamp}`;
  let id = AGENT_ID_PREFIX + base, k = 2;
  while (taken.has(id)) id = `${AGENT_ID_PREFIX}${base}-${k++}`;
  return id;
}

export function agentSeed(d: AgentDraft): Record<string, unknown> {
  const props: Record<string, unknown> = {
    mission: d.mission.replace(/\s+/g, " ").trim(),
    tier: d.tier,
    rung: d.rung,
    never: [],
    person_only: [],
    procedures: [],
    gates: REQUIRED_GATES.map((g) => ({ ...g, check: { ...g.check } })),
  };
  if (d.team) props.team = d.team;
  return props;
}

export function agentNode(id: string, d: AgentDraft): Record<string, unknown> {
  const props = agentSeed(d);
  return { id, type: "concept", title: d.name.trim(), domain: AGENT_TOPICS[0], one_liner: props.mission,
           tags: ["agent", d.tier, "role"], props };
}

export function agentCreatePayload(id: string, d: AgentDraft): { nodes: Record<string, unknown>[]; edges: Record<string, unknown>[] } {
  const nodes: Record<string, unknown>[] = [agentNode(id, d)];
  const edges: Record<string, unknown>[] = [];
  const reason = (d.why || "").replace(/\s+/g, " ").trim();
  if (reason) {
    const slug = withoutPrefix(id, AGENT_ID_PREFIX);
    const decId = "decision:role-" + slug;
    const label = d.name.trim() || slug;
    nodes.push({
      id: decId,
      type: "decision",
      title: `Why ${label} is a separate role`,
      domain: AGENT_TOPICS[0],
      one_liner: reason,
      props: { decided_by: "person", statement: reason, why: reason },
    });
    edges.push({ from: decId, to: id, type: "about" });
  }
  const parent = (d.inheritsFrom || "").trim();
  if (parent && parent !== id) {
    edges.push({ from: id, to: parent, type: "inherits_from" });
  }
  return { nodes, edges };
}

export function spaceDefaultRung(rungs: unknown[]): string {
  const count = new Map<string, number>();
  for (const r of rungs) if (typeof r === "string" && (CREATE_RUNGS as readonly string[]).includes(r)) count.set(r, (count.get(r) || 0) + 1);
  let best = "", n = 0;
  for (const r of CREATE_RUNGS) if ((count.get(r) || 0) > n) { best = r; n = count.get(r)!; }
  return best || FALLBACK_RUNG;
}

export function agentCreateHash(team = ""): string {
  return `${AGENTS_BOARD}/new${team ? `/${encodeURIComponent(team)}` : ""}`;
}

export function openAgentCreate(team = ""): void {
  location.hash = agentCreateHash(team);
}

async function readRungs(roles: AgentRole[]): Promise<unknown[]> {
  const reads = await Promise.all(roles.map((r) => api.role(cfg.owner, r.id).catch(() => null)));
  return reads.map((x: any) => x?.node?.props?.rung);
}

export async function renderAgentCreate(el: HTMLElement, live: () => boolean, team = ""): Promise<void> {
  const C = COPY.author.agentCreate;
  const R = COPY.author.role;
  const H = COPY.ui.home;
  const crumbs = `<nav class="home-crumbs"><a class="home-back" href="${AGENTS_BOARD}">‹ ${esc(H.agentsTitle)}</a></nav>`;
  if (isCommunitySpace(cfg.team)) {
    el.innerHTML = `<div class="home agents role-page agent-create"><header class="home-head"><h1>${esc(C.title)}</h1></header>
      <p class="hint">${esc(C.readOnly)}</p></div>`;
    pageTop(el, crumbs);
    return;
  }
  let roles: AgentRole[] = [];
  try { roles = buildAgentRoster(await api.roleRoster(cfg.owner)); } catch { roles = []; }
  let rungs: unknown[] = [];
  try { rungs = await readRungs(roles); } catch { rungs = []; }
  if (!live()) return;
  const taken = new Set(roles.map((r) => r.id));
  const draft: AgentDraft = { name: "", mission: "", tier: "", rung: spaceDefaultRung(rungs), team, why: "", inheritsFrom: "" };
  let step = 1;
  let busy = false;

  const chips = (name: string, keys: readonly string[], labels: Record<string, string>, cur: string) =>
    `<div class="seg ac-${name}" role="radiogroup" aria-labelledby="ac-${name}-l">${keys.map((k) =>
      `<button type="button" class="chip${k === cur ? " active" : ""}" role="radio" aria-checked="${k === cur}" data-${name}="${k}">${esc(labels[k])}</button>`).join("")}</div>`;
  const stepsBar = () => `<ol class="ac-steps">${[C.step1, C.step2, C.step3].map((s, i) =>
    `<li class="${i + 1 === step ? "is-on" : i + 1 < step ? "is-done" : ""}"${i + 1 === step ? ' aria-current="step"' : ""}><span class="ac-n">${i + 1}</span>${esc(s)}</li>`).join("")}</ol>`;
  const body = () => {
    if (step === 1) return `<section class="role-sec ac-step" data-step="1">
        <label class="ei-field"><span>${esc(C.fName)}</span><input id="ac-name" type="text" autocomplete="off" placeholder="${esc(R.jobPh)}" value="${esc(draft.name)}"/></label>
        <label class="ei-field"><span>${esc(R.fMission)}</span><textarea id="ac-mission" rows="3" placeholder="${esc(R.missionPh)}">${esc(draft.mission)}</textarea></label>
        <label class="ei-field"><span>${esc(C.fWhy)}</span><input id="ac-why" type="text" autocomplete="off" placeholder="${esc(C.whyPh)}" value="${esc(draft.why || "")}"/></label>
        <label class="ei-field"><span>${esc(C.fInherits)}</span><select id="ac-inherits"><option value="">${esc(C.inheritsNone)}</option>${roles.map((r) =>
          `<option value="${esc(r.id)}"${r.id === draft.inheritsFrom ? " selected" : ""}>${esc(r.title)}</option>`).join("")}</select></label>
      </section>`;
    if (step === 2) return `<section class="role-sec ac-step" data-step="2">
        <div class="ei-field"><span id="ac-tier-l">${esc(C.fKind)}</span>${chips("tier", CREATE_TIERS, R.tiers, draft.tier)}
          <p class="hint" id="ac-tier-hint">${esc(R.tierHints[draft.tier] || R.tierHint)}</p></div>
      </section>`;
    return `<section class="role-sec ac-step" data-step="3">
        <div class="ei-field"><span id="ac-rung-l">${esc(R.fRung)}</span>${chips("rung", CREATE_RUNGS, R.rungs, draft.rung)}
          <p class="hint">${esc(R.rungHint)}</p></div>
        <div class="ei-field"><span>${esc(C.fEffort)}</span><p class="ac-effort">${esc(C.effortDefault)}</p>
          <p class="hint">${esc(C.effortHint)}</p></div>
      </section>`;
  };
  const paint = (note = "") => {
    el.innerHTML = `<div class="home agents role-page agent-create">
      <header class="home-head"><h1>${esc(C.title)}</h1></header>
      ${stepsBar()}
      <form class="nc rc role-form ac-form" novalidate>
        ${body()}
        <p class="hint ac-msg" role="status" aria-live="polite">${note}</p>
        <div class="home-acts ac-acts">
          ${step > 1 ? `<button class="btn" type="button" data-act="back">${esc(C.back)}</button>` : `<a class="btn" href="${AGENTS_BOARD}">${esc(C.cancel)}</a>`}
          <button class="btn btn-primary" type="submit" id="ac-next">${esc(step < 3 ? C.next : C.create)}</button>
        </div>
      </form></div>`;
    pageTop(el, crumbs);
    (el.querySelector<HTMLElement>(step === 1 ? "#ac-name" : ".ac-step .chip.active, .ac-step .chip"))?.focus({ preventScroll: true });
  };
  const keep = () => {
    if (step !== 1) return;
    draft.name = (el.querySelector<HTMLInputElement>("#ac-name")?.value || "").trim();
    draft.mission = (el.querySelector<HTMLTextAreaElement>("#ac-mission")?.value || "").trim();
    draft.why = (el.querySelector<HTMLInputElement>("#ac-why")?.value || "").trim();
    draft.inheritsFrom = (el.querySelector<HTMLSelectElement>("#ac-inherits")?.value || "").trim();
  };
  const done = (id: string) => {
    el.innerHTML = `<div class="home agents role-page agent-create">
      <header class="home-head"><h1>${esc(C.doneTitle(draft.name))}</h1></header>
      <section class="role-sec ac-done">
        <p>${esc(C.doneBody)}</p>
        <p class="hint ac-host">${esc(C.hostLine)} ${WEB ? esc(C.hostWeb) : `<a href="#" data-act="hosts">${esc(C.hostLink)}</a>`}</p>
        <div class="home-acts"><a class="btn btn-primary" id="ac-open" href="${AGENTS_BOARD}/${encodeURIComponent(id)}">${esc(C.openEditor)}</a>
          <a class="btn" href="${AGENTS_BOARD}">${esc(C.toBoard)}</a></div>
      </section></div>`;
    pageTop(el, crumbs);
    el.querySelector<HTMLElement>("#ac-open")?.focus({ preventScroll: true });
  };
  const create = async () => {
    const id = agentIdFor(draft.name, taken);
    busy = true;
    paint(esc(C.creating));
    let res: any;
    try { res = await api.ingestFragment({ owner: cfg.owner, create_only: true, ...agentCreatePayload(id, draft) }); }
    catch (e: any) { res = { executed: false, error: messageOf(e, "") }; }
    busy = false;
    if (!live()) return;
    const made = res?.executed !== false && !isWriteConflict(res) && !(res?.id_conflicts || []).includes(id)
      && (res?.merged?.nodes?.created || 0) > 0;
    if (!made) {
      if (isWriteConflict(res) || (res?.id_conflicts || []).includes(id) || /exists|conflict|409/i.test(String(res?.error || ""))) taken.add(id);
      paint(`<span class="error-banner">${esc(C.createFail)}</span>${res?.error ? ` <span class="hint">${esc(String(res.error))}</span>` : ""}`);
      return;
    }
    const { invalidateAgentMap } = await import("./surfaces/agent-map");
    invalidateAgentMap();
    void import("./lnb").then((m) => m.refreshLnb({ quiet: true }));
    if (live()) done(id);
  };

  el.addEventListener("click", (e) => {
    if (!live()) return;
    const t = e.target as HTMLElement;
    if (t.closest('[data-act="hosts"]')) {
      e.preventDefault();
      void import("./surfaces/settings").then((m) => m.openSettings("apps"));
      return;
    }
    if (busy) return;
    if (t.closest('[data-act="back"]')) { keep(); step = Math.max(1, step - 1); paint(); return; }
    for (const name of ["tier", "rung"] as const) {
      const b = t.closest<HTMLElement>(`.ac-${name} [data-${name}]`);
      if (!b) continue;
      draft[name] = b.dataset[name]!;
      el.querySelectorAll<HTMLElement>(`.ac-${name} .chip`).forEach((c) => {
        const on = c.dataset[name] === draft[name];
        c.classList.toggle("active", on);
        c.setAttribute("aria-checked", String(on));
      });
      if (name === "tier") el.querySelector("#ac-tier-hint")!.textContent = R.tierHints[draft.tier] || R.tierHint;
      el.querySelector(".ac-msg")!.textContent = "";
      return;
    }
  });
  el.addEventListener("submit", (e) => {
    if (!live()) return;
    e.preventDefault();
    if (busy) return;
    keep();
    if (step === 1) {
      if (!draft.name) { paint(esc(R.needJob)); return; }
      if (!draft.mission) { paint(esc(R.needMission)); return; }
    }
    if (step === 2 && !draft.tier) { paint(esc(R.needTier)); return; }
    if (step < 3) { step++; paint(); return; }
    if (!draft.rung) { paint(esc(R.needRung)); return; }
    void create();
  });
  paint();
}
