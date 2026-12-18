import {
  parseGraphFiles,
  type BrowserFile,
  type SourceEdgeJSON,
  type SourceGraphJSON,
  type SourceNodeJSON,
} from "./folder-graph-parse";
import {
  buildMirrorNodes,
  MIRROR_WARNING,
  ORIGIN_PREFIX,
  parseMarkdownFiles,
  planMarkdownEdges,
  type VaultJSON,
  type VaultNoteJSON,
} from "./folder-md-parse";

export type { BrowserFile, SourceEdgeJSON, SourceGraphJSON, SourceNodeJSON, VaultJSON, VaultNoteJSON };
export { buildMirrorNodes, MIRROR_WARNING, ORIGIN_PREFIX, planMarkdownEdges };

export const IMPORT_CHUNK_BYTES = 3 * 1024 * 1024;
export const IMPORT_BATCH_ITEMS = 400;
const OWNER_HEADROOM_BYTES = 160;

export const TARGET_KINDS = ["concept", "decision", "record", "episode", "entity", "skip"] as const;
export const RELATION_ACTIONS = [
  "relates_to",
  "about",
  "prerequisite_of",
  "derives_from",
  "supersedes",
  "inherits_from",
  "keep",
  "fold_tags",
  "fold_prop",
  "skip",
] as const;

export type GraphTypeMapping = {
  target: string;
  title?: string | null;
  date?: string | null;
  topic?: string | null;
  tags?: string | string[] | null;
  props?: string[] | null;
  source_type_prop?: boolean;
  entity_type?: string;
};

export type GraphRelationMapping = {
  action: string;
  reverse?: boolean;
  prop?: string;
  prefix?: boolean;
  reason?: string;
};

export type GraphMapping = {
  version: number;
  namespace: string;
  format?: string;
  types: Record<string, GraphTypeMapping>;
  relations: Record<string, GraphRelationMapping>;
};

export type ParsedFolder =
  | { mode: "graph"; source: SourceGraphJSON; hasMarkdown: boolean }
  | { mode: "markdown"; vault: VaultJSON; hasGraph: boolean };

export type GraphChunkAction = "plan" | "apply";

export type GraphImportChunk<A extends GraphChunkAction = "apply"> = {
  phase: "nodes" | "edges";
  count: number;
  body: {
    action: A;
    namespace: string;
    mapping: GraphMapping;
    source: SourceGraphJSON;
    title_map?: Record<string, string>;
  };
};

export type ChunkedGraphResult<A extends GraphChunkAction = "apply"> = {
  chunks: Array<GraphImportChunk<A>>;
  tooBig: number;
  skippedIds: string[];
};

const enc = new TextEncoder();
export const jsonBytes = (value: unknown): number => enc.encode(JSON.stringify(value)).length;

export async function parseBrowserFolder(
  files: BrowserFile[],
  requested: "auto" | "graph" | "markdown" = "auto",
  namespaceOverride?: string,
): Promise<ParsedFolder> {
  const graph = requested === "markdown" ? null : await parseGraphFiles(files, namespaceOverride);
  const md = requested === "graph" ? null : await parseMarkdownFiles(files, namespaceOverride);
  const hasMd = Boolean(md && (md.notes.length || md.skipped.length));
  if (requested === "graph") {
    if (!graph) throw new Error("no supported graph files (CSV or JSON node-link) found in folder");
    return { mode: "graph", source: graph, hasMarkdown: hasMd };
  }
  if (requested === "markdown") {
    if (!md || !hasMd) throw new Error("no markdown files found in folder");
    return { mode: "markdown", vault: md, hasGraph: Boolean(graph) };
  }
  if (graph) return { mode: "graph", source: graph, hasMarkdown: hasMd };
  if (md && hasMd) return { mode: "markdown", vault: md, hasGraph: false };
  throw new Error("no supported graph or markdown files found in folder");
}

function emptySourceMeta(source: SourceGraphJSON): SourceGraphJSON {
  return {
    fmt: source.fmt,
    namespace: source.namespace,
    nodes: [],
    edges: [],
    duplicates: [],
    back_columns: [],
    dangling_edges: [],
    skipped_files: [],
    type_columns: {},
  };
}

function compactPropValue(val: unknown): unknown {
  if (typeof val === "string") {
    return val.length > 64 ? val.slice(0, 64) : val;
  }
  if (Array.isArray(val)) {
    return val.slice(0, 5).map(compactPropValue);
  }
  return val;
}

export function buildGraphSchemaSample(source: SourceGraphJSON): SourceGraphJSON {
  const perTypeCount = new Map<string, number>();
  const sampleNodes: SourceNodeJSON[] = [];
  for (const node of source.nodes) {
    const count = perTypeCount.get(node.source_type) || 0;
    if (count >= 5) continue;
    perTypeCount.set(node.source_type, count + 1);
    const props: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(node.props)) {
      props[k] = compactPropValue(v);
    }
    sampleNodes.push({
      ...node,
      title: node.title.length > 120 ? node.title.slice(0, 120) : node.title,
      props,
    });
  }
  const seenRelPairs = new Set<string>();
  const sampleEdges: SourceEdgeJSON[] = [];
  for (const edge of source.edges) {
    const key = `${edge.rel_type}\u0000${edge.src_type}\u0000${edge.dst_type}`;
    if (seenRelPairs.has(key)) continue;
    seenRelPairs.add(key);
    sampleEdges.push({ ...edge, props: {} });
  }
  return {
    fmt: source.fmt,
    namespace: source.namespace,
    nodes: sampleNodes,
    edges: sampleEdges,
    duplicates: [],
    back_columns: source.back_columns,
    dangling_edges: [],
    skipped_files: [],
    type_columns: source.type_columns,
  };
}

function chunkGraphWithAction<A extends GraphChunkAction>(
  action: A,
  source: SourceGraphJSON,
  mapping: GraphMapping,
  limit = IMPORT_CHUNK_BYTES,
): ChunkedGraphResult<A> {
  const effectiveLimit = Math.max(1024, limit - OWNER_HEADROOM_BYTES);
  const namespace = mapping.namespace || source.namespace;
  const meta = emptySourceMeta(source);
  const chunks: Array<GraphImportChunk<A>> = [];
  const skippedIds: string[] = [];
  let tooBig = 0;

  const foldActions = new Set(["fold_tags", "fold_prop"]);
  const titleById = new Map<string, string>();
  for (const n of source.nodes) titleById.set(n.source_id, n.title);

  const foldEdgesBySrc = new Map<string, SourceEdgeJSON[]>();
  const regularEdges: SourceEdgeJSON[] = [];
  for (const e of source.edges) {
    const spec = mapping.relations[e.rel_type];
    const relAct = String(spec?.action || "").toLowerCase();
    if (foldActions.has(relAct)) {
      const srcSid = spec?.reverse ? e.dst : e.src;
      const list = foldEdgesBySrc.get(srcSid) || [];
      list.push(e);
      foldEdgesBySrc.set(srcSid, list);
    } else {
      regularEdges.push(e);
    }
  }

  let curNodes: SourceNodeJSON[] = [];
  let curFoldEdges: SourceEdgeJSON[] = [];
  let curTitles: Record<string, string> = {};
  const flushNodes = () => {
    if (!curNodes.length) return;
    const hasTitles = Object.keys(curTitles).length > 0;
    chunks.push({
      phase: "nodes",
      count: curNodes.length,
      body: {
        action,
        namespace,
        mapping,
        source: { ...meta, nodes: curNodes, edges: curFoldEdges },
        ...(hasTitles ? { title_map: curTitles } : {}),
      },
    });
    curNodes = [];
    curFoldEdges = [];
    curTitles = {};
  };

  for (const node of source.nodes) {
    const attached = foldEdgesBySrc.get(node.source_id) || [];
    const nodeTitles: Record<string, string> = {};
    for (const fe of attached) {
      const spec = mapping.relations[fe.rel_type];
      const dstSid = spec?.reverse ? fe.src : fe.dst;
      const t = titleById.get(dstSid);
      if (t !== undefined) nodeTitles[dstSid] = t;
    }
    const singleBody = {
      action,
      namespace,
      mapping,
      source: { ...meta, nodes: [node], edges: attached },
      ...(Object.keys(nodeTitles).length ? { title_map: nodeTitles } : {}),
    };
    if (jsonBytes(singleBody) > effectiveLimit) {
      tooBig++;
      skippedIds.push(node.source_id);
      continue;
    }
    const nextTitles: Record<string, string> = { ...curTitles, ...nodeTitles };
    const candidateNodes = [...curNodes, node];
    const candidateEdges = attached.length ? [...curFoldEdges, ...attached] : curFoldEdges;
    const candidateBody = {
      action,
      namespace,
      mapping,
      source: { ...meta, nodes: candidateNodes, edges: candidateEdges },
      ...(Object.keys(nextTitles).length ? { title_map: nextTitles } : {}),
    };
    if (curNodes.length && (candidateNodes.length > IMPORT_BATCH_ITEMS || jsonBytes(candidateBody) > effectiveLimit)) {
      flushNodes();
      curNodes = [node];
      curFoldEdges = [...attached];
      curTitles = { ...nodeTitles };
    } else {
      curNodes = candidateNodes;
      curFoldEdges = candidateEdges;
      curTitles = nextTitles;
    }
  }
  flushNodes();

  const skippedNodeSet = new Set(skippedIds);
  let curEdges: SourceEdgeJSON[] = [];
  const flushEdges = () => {
    if (!curEdges.length) return;
    chunks.push({
      phase: "edges",
      count: curEdges.length,
      body: {
        action,
        namespace,
        mapping,
        source: { ...meta, nodes: [], edges: curEdges },
      },
    });
    curEdges = [];
  };

  for (const edge of regularEdges) {
    if (skippedNodeSet.has(edge.src) || skippedNodeSet.has(edge.dst)) continue;
    const singleBody = {
      action,
      namespace,
      mapping,
      source: { ...meta, nodes: [], edges: [edge] },
    };
    if (jsonBytes(singleBody) > effectiveLimit) {
      tooBig++;
      skippedIds.push(`${edge.src}->${edge.dst}`);
      continue;
    }
    const candidateEdges = [...curEdges, edge];
    const candidateBody = {
      action,
      namespace,
      mapping,
      source: { ...meta, nodes: [], edges: candidateEdges },
    };
    if (curEdges.length && (candidateEdges.length > IMPORT_BATCH_ITEMS || jsonBytes(candidateBody) > effectiveLimit)) {
      flushEdges();
      curEdges = [edge];
    } else {
      curEdges = candidateEdges;
    }
  }
  flushEdges();

  return { chunks, tooBig, skippedIds };
}

export function chunkGraphImportWithStats(
  source: SourceGraphJSON,
  mapping: GraphMapping,
  limit = IMPORT_CHUNK_BYTES,
): ChunkedGraphResult<"apply"> {
  return chunkGraphWithAction("apply", source, mapping, limit);
}

export function chunkGraphImport(
  source: SourceGraphJSON,
  mapping: GraphMapping,
  limit = IMPORT_CHUNK_BYTES,
): Array<GraphImportChunk<"apply">> {
  return chunkGraphImportWithStats(source, mapping, limit).chunks;
}

export function chunkGraphPlanWithStats(
  source: SourceGraphJSON,
  mapping: GraphMapping,
  limit = IMPORT_CHUNK_BYTES,
): ChunkedGraphResult<"plan"> {
  return chunkGraphWithAction("plan", source, mapping, limit);
}

function addCountMap(target: Record<string, number>, src: Record<string, number> | undefined) {
  for (const [k, v] of Object.entries(src || {})) {
    target[k] = (target[k] || 0) + Number(v || 0);
  }
}

export function mergeGraphPlans(
  results: Array<Record<string, any>>,
  source: SourceGraphJSON,
  draftMapping: GraphMapping,
  mapping: GraphMapping,
  tooBig: number,
  skippedOversized: string[],
): Record<string, any> {
  const nodesByType: Record<string, number> = {};
  const nodesByKind: Record<string, number> = {};
  const edgesByType: Record<string, number> = {};
  const edgesByAction: Record<string, number> = {};
  let nodesTotal = 0;
  let nodesPlanned = 0;
  let edgesTotal = 0;
  let edgesPlanned = 0;
  const unmappedTypes = new Set<string>();
  const unmappedRels = new Set<string>();
  const refusedEdges: any[] = [];
  const droppedFields: Record<string, Set<string>> = {};
  const relEvidence = new Set<string>();
  const collapsedEdges: any[] = [];
  const droppedSamples: any[] = [];
  let propsFolded = 0;
  let propsDropped = 0;
  const idMap: Record<string, string> = {};
  const kindMap: Record<string, string> = {};

  for (const r of results) {
    const c = r.counts || {};
    nodesTotal += Number(c.nodes_total || 0);
    nodesPlanned += Number(c.nodes_planned || 0);
    edgesTotal += Number(c.edges_total || 0);
    edgesPlanned += Number(c.edges_planned || 0);
    addCountMap(nodesByType, c.nodes_by_type);
    addCountMap(nodesByKind, c.nodes_by_kind);
    addCountMap(edgesByType, c.edges_by_type);
    addCountMap(edgesByAction, c.edges_by_action);
    for (const t of r.unmapped?.types || []) unmappedTypes.add(String(t));
    for (const rel of r.unmapped?.relations || []) unmappedRels.add(String(rel));
    refusedEdges.push(...(r.refused_edges || []));
    for (const [k, fields] of Object.entries<string[]>(r.dropped_fields || {})) {
      if (!droppedFields[k]) droppedFields[k] = new Set();
      for (const f of fields || []) droppedFields[k]!.add(f);
    }
    const el = r.edge_losses || {};
    for (const rt of el.relation_types_in_evidence || []) relEvidence.add(String(rt));
    propsFolded += Number(el.props_folded_into_evidence || 0);
    propsDropped += Number(el.props_dropped || 0);
    if (droppedSamples.length < 20) {
      for (const s of el.props_dropped_samples || []) {
        if (droppedSamples.length < 20) droppedSamples.push(s);
      }
    }
    collapsedEdges.push(...(el.collapsed_edges || []));
    Object.assign(idMap, r.id_map || {});
    Object.assign(kindMap, r.kind_map || {});
  }

  return {
    executed: true,
    applied: false,
    action: "plan",
    format: source.fmt,
    namespace: mapping.namespace || source.namespace,
    draft_mapping: draftMapping,
    mapping,
    counts: {
      nodes_total: nodesTotal,
      nodes_planned: nodesPlanned,
      nodes_by_type: nodesByType,
      nodes_by_kind: nodesByKind,
      edges_total: edgesTotal,
      edges_planned: edgesPlanned,
      edges_by_type: edgesByType,
      edges_by_action: edgesByAction,
      back_columns_deduplicated: source.back_columns.length,
    },
    unmapped: {
      types: [...unmappedTypes].sort(),
      relations: [...unmappedRels].sort(),
    },
    refused_edges: refusedEdges,
    dropped_fields: Object.fromEntries(
      Object.entries(droppedFields).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)).map(([k, s]) => [k, [...s].sort()]),
    ),
    edge_losses: {
      relation_types_in_evidence: [...relEvidence].sort(),
      props_folded_into_evidence: propsFolded,
      props_dropped: propsDropped,
      props_dropped_samples: droppedSamples,
      collapsed_edges: collapsedEdges,
    },
    duplicates: source.duplicates,
    dangling_edges: source.dangling_edges,
    back_columns: source.back_columns,
    skipped_files: source.skipped_files,
    too_big: tooBig,
    skipped_oversized: skippedOversized,
    id_map: idMap,
    kind_map: kindMap,
    warning: null,
  };
}

export function chunkMarkdownMirrorWithStats(
  nodes: Array<Record<string, unknown>>,
  edges: Array<Record<string, unknown>>,
  limit = IMPORT_CHUNK_BYTES,
): {
  chunks: Array<{ nodes: Array<Record<string, unknown>>; edges: Array<Record<string, unknown>> }>;
  tooBig: number;
} {
  const effectiveLimit = Math.max(1024, limit - OWNER_HEADROOM_BYTES);
  const out: Array<{ nodes: Array<Record<string, unknown>>; edges: Array<Record<string, unknown>> }> = [];
  let curNodes: Array<Record<string, unknown>> = [];
  let curEdges: Array<Record<string, unknown>> = [];
  let tooBig = 0;

  const flush = () => {
    if (!curNodes.length && !curEdges.length) return;
    out.push({ nodes: curNodes, edges: curEdges });
    curNodes = [];
    curEdges = [];
  };

  for (const node of nodes) {
    if (jsonBytes({ nodes: [node], edges: [] }) > effectiveLimit) {
      tooBig++;
      continue;
    }
    const cand = { nodes: [...curNodes, node], edges: curEdges };
    if ((curNodes.length || curEdges.length)
        && (cand.nodes.length + cand.edges.length > IMPORT_BATCH_ITEMS || jsonBytes(cand) > effectiveLimit)) {
      flush();
      curNodes = [node];
    } else {
      curNodes.push(node);
    }
  }

  for (const edge of edges) {
    if (jsonBytes({ nodes: [], edges: [edge] }) > effectiveLimit) {
      tooBig++;
      continue;
    }
    const cand = { nodes: curNodes, edges: [...curEdges, edge] };
    if ((curNodes.length || curEdges.length)
        && (cand.nodes.length + cand.edges.length > IMPORT_BATCH_ITEMS || jsonBytes(cand) > effectiveLimit)) {
      flush();
      curEdges = [edge];
    } else {
      curEdges.push(edge);
    }
  }

  flush();
  return { chunks: out, tooBig };
}

export function chunkMarkdownMirror(
  nodes: Array<Record<string, unknown>>,
  edges: Array<Record<string, unknown>>,
  limit = IMPORT_CHUNK_BYTES,
): Array<{ nodes: Array<Record<string, unknown>>; edges: Array<Record<string, unknown>> }> {
  return chunkMarkdownMirrorWithStats(nodes, edges, limit).chunks;
}
