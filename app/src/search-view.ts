import { COPY } from "./copy";
import { esc } from "./components";
import { searchHash, type Group, type Hit } from "./search-results";

function rowHtml(h: Hit, i: number, cls: string): string {
  const mark = h.kind === "docs" ? "≡" : h.semantic ? "≈" : "≡";
  return `
      <button class="${cls}" role="option" data-hit="${i}" data-kind="${h.kind}" data-id="${esc(h.id)}">
        <span class="tb-mark">${mark}</span>
        <span class="tb-rmain">
          <span class="tb-rtitle">${esc(h.title)}</span>
          ${h.snippet ? `<span class="hint tb-rsnip">${esc(h.snippet)}</span>` : ""}
          ${h.body ? `<span class="hint tb-rsnip tb-rbody">${esc(COPY.search.bodyLine(h.body))}</span>` : ""}
          ${h.temporal ? `<span class="hint">${esc(h.temporal)}</span>` : ""}
        </span>
        <span class="hint tb-rmeta">${esc(h.topic)}</span>
      </button>`;
}

export function groupsHtml(groups: Group[], q: string, cls = "tb-row"): string {
  let i = 0;
  const rows = (hs: Hit[]) => hs.map((h) => rowHtml(h, i++, cls)).join("");
  return groups.map((g) => {
    const body = g.key === "agents"
      ? g.sections.map((s) => `<p class="hint tb-gsub">${esc(COPY.search.agentKinds[s.kind])}</p>${rows(s.hits)}`).join("")
      : rows(g.hits);
    const more = g.more > 0
      ? `<a class="tb-gmore" href="${searchHash(q)}">${esc(COPY.search.allResults)} · ${g.more}</a>` : "";
    return `<div class="tb-group" role="group" data-group="${g.key}" aria-label="${esc(COPY.search.groups[g.key])}">
      <p class="tb-ghead">${esc(COPY.search.groups[g.key])}</p>${body}${more}</div>`;
  }).join("");
}
