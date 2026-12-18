import { esc } from "./components";
import { COPY } from "./copy";
import { docTitle } from "./doc-title";
import { applyDefaults, foldsOwnRows, ownKey } from "./lnb-tree";
import type { TopicEntry, TopicTreeModel } from "./nav-model";
import { ALL, hashFor } from "./nav-state";
import type { Entry, Mode, Sel } from "./nav-state";

export const nodesKey = (path: string): string => `nodes:${path}`;

export type TopicNode = { seg: string; path: string; entry?: TopicEntry; kids: TopicNode[] };

export function nestTopics(topics: TopicEntry[]): TopicNode[] {
  const root: TopicNode = { seg: "", path: "", kids: [] };
  for (const t of topics) {
    const segs = t.path.split("/").filter(Boolean);
    let cur = root;
    segs.forEach((seg, i) => {
      const path = segs.slice(0, i + 1).join("/");
      let next = cur.kids.find((k) => k.path === path);
      if (!next) { next = { seg, path, kids: [] }; cur.kids.push(next); }
      cur = next;
    });
    cur.entry = t;
  }
  return root.kids;
}

export type TreeOpts = {
  expanded: Set<string>;
  seen: Set<string>;
  active: Sel | null;
  tint?: (domain: string) => string;
  ring?: string;
};

const subDocs = (n: TopicNode): number =>
  (n.entry?.docCount || 0) + n.kids.reduce((s, k) => s + subDocs(k), 0);

function topicOn(n: TopicNode, a: Sel | null): boolean {
  return !!a && a.kind === "topic" && a.topic === n.path;
}

function docRow(d: { doc_id: string; title: string; node_id?: string; depth?: number }, domain: string,
                level: number, o: TreeOpts): string {
  const depth = Math.min(Math.max(Number(d.depth ?? 0), 0), 8);
  const a = o.active;
  const on = !!a && a.kind === "doc" && a.doc === d.doc_id;
  const tip = d.node_id ? COPY.ui.lnb.depthTip(Number(d.depth ?? 0)) : "";
  return `<button class="lnb-doc${on ? " on" : ""}" type="button" role="treeitem" aria-level="${level + depth}"${
    on ? ' aria-selected="true"' : ""} data-doc="${esc(d.doc_id)}" data-node="${esc(d.node_id || "")}" data-dom="${esc(domain)}"
    style="--lvl:${depth};--ink:${Math.min(depth, 2)}${o.tint?.(domain) || ""}" data-tip="${esc(tip)}">
    <span class="lnb-dot" aria-hidden="true"></span><span class="lnb-dtitle">${esc(docTitle(d.title))}</span>
  </button>`;
}

function nodeRow(n: { id: string; title: string; kind: string }, domain: string, level: number, o: TreeOpts): string {
  const a = o.active;
  const on = !!a && a.kind === "node" && a.id === n.id;
  const kind = (COPY.author.kinds as Record<string, string>)[n.kind] || n.kind;
  return `<button class="lnb-doc lnb-node${on ? " on" : ""}" type="button" role="treeitem" aria-level="${level}"${
    on ? ' aria-selected="true"' : ""} data-nodeid="${esc(n.id)}" data-dom="${esc(domain)}"
    style="--lvl:0;--ink:2${o.tint?.(domain) || ""}" data-tip="${esc(kind)}">
    <span class="${n.kind === "decision" ? "lnb-pdot" : "lnb-dot"}" aria-hidden="true"></span><span class="lnb-dtitle">${esc(n.title)}</span>
  </button>`;
}

function foldRow(cls: string, attr: string, path: string, open: boolean, label: string, level: number): string {
  return `<button class="lnb-fold${cls}" type="button" role="treeitem" aria-level="${level}"
      ${attr}="${esc(path)}" aria-expanded="${open}">
      <span class="lnb-caret${open ? " open" : ""}" aria-hidden="true">›</span>
      <span class="lnb-fname">${esc(label)}</span></button>`;
}

export function topicRows(n: TopicNode, o: TreeOpts, level = 1): string {
  const open = o.expanded.has(n.path);
  const on = topicOn(n, o.active);
  const docsHere = subDocs(n);
  const style = (o.tint?.(n.path) || "").replace(/^;/, "");
  const head = `<div class="lnb-grow${on ? " on" : ""}">
    <button class="lnb-group${on ? " on" : ""}" type="button" role="treeitem" aria-level="${level}" style="${style}"
      ${on ? 'aria-selected="true" ' : ""}data-group="${esc(n.path)}"
      aria-expanded="${open}" data-tip="${esc(COPY.ui.home.count(docsHere))}">
      <span class="lnb-caret${open ? " open" : ""}" aria-hidden="true">›</span>
      <span class="lnb-gring" aria-hidden="true">${o.ring || ""}</span><span class="lnb-gname">${esc(n.seg)}</span>
      <span class="lnb-gcount">${docsHere ? esc(COPY.ui.lnb.docCount(docsHere)) : "·"}</span>
    </button>
  </div>`;
  if (!open) return head;
  const docs = n.entry?.docs || [];
  let own = docs.map((d) => docRow(d, n.path, level + 1, o)).join("");
  if (foldsOwnRows(n) && docs.length) {
    const ownOpen = o.expanded.has(ownKey(n.path));
    own = foldRow("", "data-fold", n.path, ownOpen, COPY.ui.lnb.ownItems(docs.length), level + 1)
      + (ownOpen ? `<div class="lnb-docs" role="group">${own}</div>` : "");
  }
  const kids = n.kids.map((k) => topicRows(k, o, level + 1)).join("");
  const count = n.entry?.nodeCount || 0;
  let nodes = "";
  if (count) {
    const nOpen = o.expanded.has(nodesKey(n.path));
    nodes = foldRow(" lnb-nfold", "data-nfold", n.path, nOpen, COPY.ui.lnb.nodeItems(count), level + 1)
      + (nOpen ? `<div class="lnb-docs" role="group">${
        (n.entry?.nodes || []).map((x) => nodeRow(x, n.path, level + 2, o)).join("")}</div>` : "");
  }
  const empty = own || kids || nodes ? "" : `<p class="lnb-none hint">${esc(COPY.ui.home.topicEmpty)}</p>`;
  return head + `<div class="lnb-docs" role="group">${own}${kids}${nodes}${empty}</div>`;
}

export function treeHtml(model: TopicTreeModel, o: TreeOpts): string {
  const tops = nestTopics(model.topics);
  applyDefaults(tops, o.expanded, o.seen);
  let html = `<div class="lnb-tree" role="tree">${tops.map((n) => topicRows(n, o)).join("")}`;
  if (model.unfiled.length) {
    const open = o.expanded.has("");
    html += `<button class="lnb-group" type="button" data-group="" aria-expanded="${open}"
        data-tip="${esc(COPY.ui.lnb.unfiledTip)}">
        <span class="lnb-caret${open ? " open" : ""}" aria-hidden="true">›</span>
        <span class="lnb-gname lnb-unfiled">${esc(COPY.ui.lnb.unfiled)}</span>
        <span class="lnb-gcount">${model.unfiled.length}</span></button>`;
    if (open) html += `<div class="lnb-docs" role="group">${model.unfiled.map((d) => docRow(d, "", 2, o)).join("")}</div>`;
  }
  return html + `</div>`;
}

export function topicOfDoc(model: TopicTreeModel, docId: string): string {
  return model.topics.find((t) => t.docs.some((d) => d.doc_id === docId))?.path || "";
}

export function topicOfNode(model: TopicTreeModel, id: string): string {
  return model.topics.find((t) => t.nodes.some((n) => n.id === id))?.path || "";
}

export function revealPaths(topic: string): string[] {
  const segs = topic.split("/").filter(Boolean);
  return segs.map((_, i) => segs.slice(0, i + 1).join("/"));
}

export type RowHit =
  | { kind: "home" }
  | { kind: "topic"; topic: string }
  | { kind: "node"; id: string; topic: string }
  | { kind: "doc"; doc: string; node?: string; topic: string };

export type RowAct = { hash: string } | { entry: Entry };

export function rowMode(here: Mode | "agents" | null, remembered: Mode): Mode {
  return here === "docs" || here === "graph" ? here : remembered;
}

export function rowAct(here: Mode | "agents" | null, remembered: Mode, hit: RowHit): RowAct {
  const mode = rowMode(here, remembered);
  const inPlace = here === "graph";
  if (hit.kind === "home") {
    if (inPlace) return { entry: { via: "lnb-topic", topic: null } };
    return { hash: hashFor(mode, ALL) };
  }
  if (hit.kind === "topic") {
    if (inPlace) return { entry: { via: "lnb-topic", topic: hit.topic || null } };
    return { hash: hashFor(mode, { kind: "topic", topic: hit.topic }) };
  }
  if (hit.kind === "node") {
    if (inPlace) return { entry: { via: "lnb-node", id: hit.id, domain: hit.topic || undefined } };
    return { hash: hashFor(mode, mode === "graph" ? { kind: "node", id: hit.id, topic: hit.topic || undefined } : { kind: "node", id: hit.id }) };
  }
  if (inPlace) return hit.node
    ? { entry: { via: "lnb-node", id: hit.node, domain: hit.topic || undefined } }
    : { entry: { via: "reader", doc: hit.doc } };
  if (mode === "docs") return { hash: hashFor("docs", { kind: "doc", doc: hit.doc }) };
  return { hash: hashFor("graph", { kind: "doc", doc: hit.doc, node: hit.node || undefined, topic: hit.topic || undefined }) };
}

export function topicClick(selected: boolean): "toggle" | "select" {
  return selected ? "toggle" : "select";
}
