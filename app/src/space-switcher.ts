import { cfg, communitiesApi, isCommunitySpace, teamsApi } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { icon } from "./icons";
import { createSpacePicker, currentSpace, kindOf, menuView, type CurrentSpace, type SpaceDeps,
         type SpaceKind, type SpaceRow } from "./space-picker";

function appDeps(): SpaceDeps {
  return {
    cfg, teamsApi, communitiesApi, isCommunitySpace,
    unifiedName: COPY.ui.settingsUi.spaceUnified,
    retainBeforeSwitch: () => import("./view-retained").then((m) => m.retainBeforeSwitch()),
    ensureTeam: (team, name) => import("./team-key").then((m) => m.ensureTeamCredential(team, name)),
    reload: () => location.reload(),
  };
}

type Picker = ReturnType<typeof createSpacePicker>;

const READABLE_EM = 5;

function nameOf(c: CurrentSpace): string {
  const U = COPY.ui.settingsUi;
  if (c.kind === "personal") return U.spacePersonal;
  return c.name || (c.kind === "team" ? U.spaceUnnamedTeam : U.spaceUnnamedCommunity);
}

let mounted = false;

export function mountSpaceSwitcher(deps: SpaceDeps = appDeps()): void {
  const slot = document.getElementById("tb-space");
  if (mounted || !slot) return;
  const head: HTMLElement = slot;
  mounted = true;
  const U = COPY.ui.settingsUi;
  const picker: Picker = createSpacePicker(deps);
  const here = (): SpaceKind => kindOf(deps.cfg.team, deps.isCommunitySpace);

  let menu: { el: HTMLElement; paint: () => void; close: () => void } | null = null;
  let query = "";
  let choosing = "";

  head.innerHTML = `<button type="button" class="space-switch" aria-haspopup="dialog" aria-expanded="false"
      data-tip="${esc(U.spaceSwitchTip)}"></button><span class="tb-space-sep" aria-hidden="true"></span>`;
  const button = head.querySelector<HTMLButtonElement>(".space-switch")!;
  function paintHead(): void {
    const c = currentSpace(picker.model, deps.cfg.team, deps.cfg.teamName || "", deps.isCommunitySpace);
    const name = nameOf(c);
    const ro = c.readOnly ? `<span class="space-ro">${icon("lock", 12)}<span class="space-ro-text">${esc(U.spaceReadOnly)}</span></span>` : "";
    button.setAttribute("aria-label", `${U.space}: ${name}${c.readOnly ? ` · ${U.spaceReadOnly}` : ""}`);
    button.innerHTML = `<span class="space-name">${esc(name)}</span>${ro}
      <span class="space-caret" aria-hidden="true">${icon("chevron-left", 14)}</span>`;
    fit();
  }

  function fit(): void {
    head.removeAttribute("data-tight");
    head.removeAttribute("data-ro-short");
    const n = button.querySelector<HTMLElement>(".space-name");
    if (!n) return;
    const em = parseFloat(getComputedStyle(n).fontSize) || 13;
    const unreadable = () => n.scrollWidth > n.clientWidth + 1 && n.clientWidth < READABLE_EM * em;
    if (!unreadable()) return;
    head.setAttribute("data-tight", "");
    if (unreadable() && button.querySelector(".space-ro-text")) head.setAttribute("data-ro-short", "");
  }
  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => fit());
    for (const el of [document.getElementById("lnb-top")]) if (el) ro.observe(el);
  }
  if ("fonts" in document) {
    void document.fonts.ready.then(() => fit());
    document.fonts.addEventListener("loadingdone", () => fit());
  }

  function rowHtml(kind: SpaceKind, r: SpaceRow): string {
    const name = kind === "personal" ? U.spacePersonal : r.name;
    const off = picker.model.busy || r.state !== "active";
    const opening = choosing === r.id && picker.model.busy;
    const sub = opening ? U.spaceOpening
      : kind === "personal" ? U.spacePersonalHint
      : r.state === "pending" ? U.spacePending : r.state === "suspended" ? U.spaceSuspended
      : kind === "community" ? (r.unified ? U.spaceUnifiedHint : U.spaceReadOnly) : "";
    const lock = kind === "community" && !opening ? icon("lock", 12) : "";
    return `<button type="button" class="ctx-item space-row${r.state !== "active" ? " space-row-off" : ""}" role="radio"
        aria-checked="${r.current}" data-kind="${kind}" data-space="${esc(r.id)}"${off ? ' aria-disabled="true"' : ""}>
      <span class="space-row-text"><span class="space-row-name">${esc(name)}</span>${
        sub ? `<span class="space-row-sub">${lock}${esc(sub)}</span>` : ""}</span>
      <span class="space-row-end">${r.current ? `${icon("check", 14)}<span class="space-vh">${esc(U.spaceInUse)}</span>` : ""}</span>
    </button>`;
  }

  function menuHtml(): string {
    const v = menuView(picker.model, query, U.spacePersonal, here());
    const label = (s: string) => `<div class="lnb-sec-label space-group-label">${esc(s)}</div>`;
    const note = (s: string) => `<p class="space-note">${esc(s)}</p>`;
    const group = (name: string, inner: string, radio = true) =>
      `<div class="space-group"${radio ? ` role="radiogroup" aria-label="${esc(name)}"` : ""}>${inner}</div>`;
    let body = "";
    if (v.personal) body += group(U.spacePersonal, picker.rows("personal").map((r) => rowHtml("personal", r)).join(""));
    if (v.teams.state === "failed")
      body += group(U.spaceTeams, label(U.spaceTeams) + note(U.spaceListFailed)
        + `<button type="button" class="btn btn-quiet space-retry">${esc(COPY.ui.lnb.retry)}</button>`, false);
    else if (v.teams.state === "loading") body += group(U.spaceTeams, label(U.spaceTeams) + note(COPY.ui.lnb.loading), false);
    else if (v.teams.state === "none") body += group(U.spaceTeams, label(U.spaceTeams) + note(U.spaceNone), false);
    else if (v.teams.rows.length)
      body += group(U.spaceTeams, label(U.spaceTeams) + v.teams.rows.map((r) => rowHtml("team", r)).join(""));
    const communities = v.unified ? U.spaceCommunity : U.spaceCommunities;
    if (v.communities.length)
      body += group(communities, label(communities) + v.communities.map((r) => rowHtml("community", r)).join(""));
    if (v.empty) body += `<p class="space-note space-nomatch">${esc(U.spaceNoMatch)}</p>`;
    const foot = v.foot === "readOnly" ? U.spaceCommunityReadOnly : v.foot === "activation" ? U.spaceActivationHint : "";
    const find = v.find ? `<div class="space-find">${icon("search", 14)}<input class="space-find-input" type="search"
        placeholder="${esc(U.spaceFind)}" aria-label="${esc(U.spaceFind)}" value="${esc(query)}" autocomplete="off" spellcheck="false" /></div>` : "";
    return `${find}<div class="space-list">${body}</div>${foot ? `<p class="space-foot">${esc(foot)}</p>` : ""}`;
  }

  function placeMenu(el: HTMLElement, anchor: HTMLElement): void {
    const a = anchor.getBoundingClientRect();
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    const gap = rem / 4, edge = rem / 2;
    const width = Math.min(Math.max(15 * rem, a.width), innerWidth - edge * 2);
    const left = Math.max(edge, Math.min(a.left, innerWidth - edge - width));
    const top = a.bottom + gap;
    el.style.left = `${Math.round(left)}px`;
    el.style.width = `${Math.round(width)}px`;
    el.style.top = `${Math.round(top)}px`;
    el.style.maxHeight = `${Math.round(innerHeight - top - edge)}px`;
  }

  function openMenu(anchor: HTMLElement): void {
    const el = document.createElement("div");
    el.className = "space-menu";
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-label", U.space);
    const paint = () => {
      const typing = document.activeElement?.classList.contains("space-find-input");
      el.innerHTML = menuHtml();
      if (typing) {
        const i = el.querySelector<HTMLInputElement>(".space-find-input");
        i?.focus();
        i?.setSelectionRange(query.length, query.length);
      }
    };
    const reflow = () => placeMenu(el, anchor);
    const close = (refocus = false) => {
      el.remove();
      menu = null;
      query = "";
      anchor.setAttribute("aria-expanded", "false");
      document.removeEventListener("pointerdown", onOut, true);
      document.removeEventListener("keydown", onKey, true);
      removeEventListener("resize", reflow);
      if (refocus) anchor.focus();
    };
    const onOut = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!el.contains(t) && !head.contains(t)) close();
    };
    const stops = () => [...el.querySelectorAll<HTMLElement>(".space-find-input, .space-row, .space-retry")];
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.stopPropagation(); close(true); return; }
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      const list = stops(), i = list.indexOf(document.activeElement as HTMLElement);
      const next = list[(i + (e.key === "ArrowDown" ? 1 : -1) + list.length) % list.length];
      if (next) { e.preventDefault(); next.focus(); }
    };
    paint();
    document.body.appendChild(el);
    reflow();
    anchor.setAttribute("aria-expanded", "true");
    document.addEventListener("pointerdown", onOut, true);
    document.addEventListener("keydown", onKey, true);
    addEventListener("resize", reflow);
    el.addEventListener("input", (e) => {
      const t = e.target as HTMLInputElement;
      if (!t.classList.contains("space-find-input")) return;
      query = t.value;
      paint();
    });
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest(".space-retry")) {
        picker.model.teams = { load: "loading" };
        paint();
        void picker.load().then(() => { paintHead(); menu?.paint(); });
        return;
      }
      const row = t.closest<HTMLElement>(".space-row");
      if (!row || row.getAttribute("aria-disabled") === "true") return;
      picker.setKind(row.dataset.kind as SpaceKind);
      choosing = row.dataset.space || "";
      void picker.choose(choosing, paint).then((ok) => { if (!ok) close(true); });
    });
    menu = { el, paint, close };
    const find = matchMedia("(pointer: fine)").matches ? el.querySelector<HTMLElement>(".space-find-input") : null;
    const first = find || el.querySelector<HTMLElement>('.space-row[aria-checked="true"]');
    first?.focus({ preventScroll: true });
  }

  button.addEventListener("click", () => {
    if (menu) menu.close();
    else openMenu(button);
  });

  paintHead();
  void picker.load().then(() => { paintHead(); menu?.paint(); });
}
