import "../src/app.css";
import { api, cfg, isCommunitySpace, remote } from "../src/api";
import type { NavTreeRes } from "../src/api";
import { COPY } from "../src/copy";
import { esc } from "../src/components";
import { mountLnb } from "../src/lnb";
import { mountSpaceSwitcher } from "../src/space-switcher";
import { kindOf } from "../src/space-picker";
import { mountGnbSearch } from "../src/gnb-search";

type Team = { id: string; name: string; role: string; status: string };
const TEAMS: Team[] = [
  { id: "t-acme", name: "Acme Research", role: "editor", status: "active" },
  { id: "t-field", name: "Field Notes", role: "viewer", status: "active" },
  { id: "t-seoul", name: "서울 도시 연구회", role: "admin", status: "active" },
  { id: "t-guild", name: "Design Guild", role: "viewer", status: "pending" },
  { id: "t-lab", name: "Old Lab", role: "viewer", status: "suspended" },
  { id: "t-gone", name: "Deleted Team", role: "viewer", status: "deleted" },
];
const MANY_NAMES = ["Acme Research", "Field Notes", "서울 도시 연구회", "Design Guild", "Old Lab",
  "Platform Reliability and Incident Review", "Billing", "Customer Interviews", "Data Science Reading Group",
  "Docs Crew", "Growth", "Hiring Loop", "Infra On Call", "Legal and Privacy", "Mobile", "Onboarding",
  "Partnerships", "Pricing Lab", "Quality", "Release Train", "Search Quality", "Support Escalations", "Writers Room"];
const MANY: Team[] = MANY_NAMES.map((name, i) => ({ id: i === 0 ? "t-acme" : `t-m${i}`, name, role: "viewer",
  status: name === "Design Guild" ? "pending" : name === "Old Lab" ? "suspended" : "active" }));
const params = new URLSearchParams(location.search);
const UNIFIED = params.get("world") === "unified";
const COMMUNITIES = UNIFIED
  ? [{ id: "community:c-commons", name: "Vinc Community", role: params.get("role") === "operator" ? "operator" : "reader" }]
  : [{ id: "community:c-physics", name: "Open Physics", role: "member" },
     { id: "community:c-lit", name: "한국 문학 읽기", role: "member" }];

const STATES = ["personal", "team", "community", "menu", "many", "failed", "collapsed", "local"] as const;
type State = typeof STATES[number];
const state: State = (STATES as readonly string[]).includes(params.get("state") || "") ? params.get("state") as State : "team";
const openAtStart = params.get("open") === "1" || (params.get("open") !== "0" && ["menu", "many", "failed"].includes(state));

let team = params.has("space") ? (params.get("space") === "personal" ? "" : params.get("space") || "")
  : state === "personal" || state === "local" ? "" : state === "community" ? COMMUNITIES[0].id : "t-acme";
const NAME_KEY = "dev.space-switcher.name";
let teamName = state === "failed" ? "Acme Research" : params.has("space") ? sessionStorage.getItem(NAME_KEY) || "" : "";
if (state !== "local") {
  Object.defineProperty(cfg, "team", { configurable: true, get: () => team, set: (v: string) => { if (v !== team) teamName = ""; team = v || ""; } });
  Object.defineProperty(cfg, "teamName", { configurable: true, get: () => (team ? teamName : ""),
    set: (v: string) => { teamName = v || ""; sessionStorage.setItem(NAME_KEY, teamName); } });
}

type Doc = [title: string, depth?: number];
function group(domain: string, docs: Doc[]) {
  return { domain, concepts: docs.length, docs: docs.map(([title, depth = 0], i) => ({
    doc_id: `doc:${domain}/${i}`, title, updated_at: "", node_id: `concept:${domain.replace(/\//g, ".")}.${i}`,
    node_title: title, depth })) };
}
const TREES: Record<"personal" | "team" | "community", NavTreeRes> = {
  personal: { executed: true, unfiled: [], domains: [
    group("notes/reading", [["Books this year"], ["How to read a paper", 1]]),
    group("notes/projects", [["Garden plan"], ["Kitchen remodel"]]),
  ] },
  team: { executed: true, unfiled: [], domains: [
    group("research/experiments", [["Protocol template"], ["Run log March"], ["Calibration", 1]]),
    group("research/papers", [["Reading list"], ["Draft: sensor drift"]]),
  ] },
  community: { executed: true, unfiled: [], domains: [
    group("physics/mechanics", [["Newton's laws"], ["Conservation of energy", 1]]),
    group("physics/optics", [["Refraction"], ["Thin lenses"]]),
  ] },
};

async function main(): Promise<void> {
  cfg.lang = params.get("lang") === "ko" ? "ko" : "en";
  document.documentElement.lang = cfg.lang;
  document.documentElement.dataset.skin = params.get("skin") === "web" ? "web" : "desktop";
  document.documentElement.dataset.theme = params.get("theme") === "light" ? "light" : "dark";
  location.hash = "#home";
  try { localStorage.setItem("vinc.shell.lnb", state === "collapsed" ? "closed" : "open"); } catch {  }

  const realFetch = window.fetch.bind(window);
  const page = await (await realFetch("/index.html")).text();
  const shell = new DOMParser().parseFromString(page, "text/html").getElementById("shell")!;
  document.body.prepend(document.importNode(shell, true));
  window.fetch = async () => new Response(JSON.stringify({ executed: false }), { status: 200, headers: { "content-type": "application/json" } });
  (api as unknown as { navTree: () => Promise<NavTreeRes> }).navTree = async () => TREES[kindOf(cfg.team, isCommunitySpace)];

  mountGnbSearch();
  mountLnb();
  if (params.get("view") === "graph") {
    document.getElementById("shell")!.dataset.surface = "view";
    document.getElementById("tb-to-docs")?.setAttribute("aria-pressed", "false");
    document.getElementById("tb-to-graph")?.setAttribute("aria-pressed", "true");
  }

  if (state === "local") { if (remote()) mountSpaceSwitcher(); document.body.dataset.ready = "1"; return; }
  let attempts = 0;
  mountSpaceSwitcher({
    cfg, isCommunitySpace, unifiedName: COPY.ui.settingsUi.spaceUnified,
    teamsApi: { list: async () => {
      if (state === "failed" && attempts++ === 0) throw new Error("offline");
      return state === "many" ? MANY : TEAMS;
    } },
    communitiesApi: { list: async () => COMMUNITIES },
    retainBeforeSwitch: () => new Promise((r) => setTimeout(r, 400)),
    reload: () => {
      const p = new URLSearchParams(location.search);
      p.set("space", cfg.team || "personal");
      p.set("state", kindOf(cfg.team, isCommunitySpace));
      p.delete("open");
      location.search = p.toString();
    },
  });
  await new Promise((r) => setTimeout(r, 50));
  if (openAtStart) {
    await new Promise((r) => setTimeout(r, 400));
    document.querySelector<HTMLElement>(".space-switch")?.click();
  }
  document.body.dataset.ready = "1";
}
void main();
