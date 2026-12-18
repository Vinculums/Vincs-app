// ── OpenClaw SDK 계약 (검증본 미러) ──────────────────────────────────────────

export type MemoryCorpusSearchResult = {
  corpus: string;
  path: string;
  title?: string;
  kind?: string;
  score: number;
  snippet: string;
  id?: string;
  startLine?: number;
  endLine?: number;
  citation?: string;
  source?: string;
  provenanceLabel?: string;
  sourceType?: string;
  sourcePath?: string;
  updatedAt?: string;
  temporal?: Record<string, unknown>;
};

export type MemoryCorpusGetResult = {
  corpus: string;
  path: string;
  title?: string;
  kind?: string;
  content: string;
  fromLine: number;
  lineCount: number;
  id?: string;
  provenanceLabel?: string;
  sourceType?: string;
  sourcePath?: string;
  updatedAt?: string;
  temporal?: Record<string, unknown>;
};

export type MemoryCorpusSupplement = {
  search(params: {
    query: string;
    maxResults?: number;
    agentId?: string;
    agentSessionKey?: string;
    sandboxed?: boolean;
    mode?: "general" | "current" | "historical";
    historical?: boolean;
    as_of?: string;
    known_at?: string;
  }): Promise<MemoryCorpusSearchResult[]>;
  get(params: {
    lookup: string;
    fromLine?: number;
    lineCount?: number;
    agentId?: string;
    agentSessionKey?: string;
    sandboxed?: boolean;
  }): Promise<MemoryCorpusGetResult | null>;
};

// ── 설정 ─────────────────────────────────────────────────────────────────────

export type VincSupplementOptions = {
  url: string;
  apiKey: string;
  maxResults?: number;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
  log?: { warn(msg: string): void };
};

const CORPUS = "vinc";
export const DOC_PREFIX = "vinc://doc/";
export const NODE_PREFIX = "vinc://node/";
export const HUB_SEARCH_LIMIT_MAX = 50;

// ── 허브 JSON-RPC 클라이언트 ─────────────────────────────────────────────────

type RpcBody = {
  error?: { code?: number; message?: string };
  result?: {
    isError?: boolean;
    structuredContent?: unknown;
    content?: Array<{ type?: string; text?: string }>;
  };
};

function parseSse(raw: string): RpcBody {
  for (const event of raw.split(/\n\n+/)) {
    const data = event
      .split("\n")
      .filter((l) => l.startsWith("data:"))
      .map((l) => l.slice(5).trim())
      .join("");
    if (!data) continue;
    try {
      const parsed = JSON.parse(data) as RpcBody;
      if (parsed.result !== undefined || parsed.error !== undefined) return parsed;
    } catch {
    }
  }
  throw new Error("vinc hub: no JSON-RPC response in event stream");
}

export type HubConnection = Required<Pick<VincSupplementOptions, "url" | "apiKey" | "timeoutMs" | "fetchImpl">>;

export function hubConnection(options: VincSupplementOptions): HubConnection {
  return {
    url: options.url,
    apiKey: options.apiKey,
    timeoutMs: options.timeoutMs ?? 10_000,
    fetchImpl: options.fetchImpl ?? fetch,
  };
}

export async function callTool(
  o: HubConnection,
  name: string,
  args: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  const res = await o.fetchImpl(o.url, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      authorization: `Bearer ${o.apiKey}`,
    },
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: { name, arguments: args },
    }),
    signal: AbortSignal.timeout(o.timeoutMs),
  });
  if (!res.ok) throw new Error(`vinc hub HTTP ${res.status}`);
  const ctype = res.headers.get("content-type") ?? "";
  const body: RpcBody = ctype.includes("text/event-stream")
    ? parseSse(await res.text())
    : ((await res.json()) as RpcBody);
  if (body.error) {
    throw new Error(`vinc hub RPC ${body.error.code ?? "?"}: ${body.error.message ?? ""}`);
  }
  const result = body.result ?? {};
  if (result.isError) {
    const text = (result.content ?? []).find((c) => c.type === "text")?.text ?? "unknown";
    throw new Error(`vinc tool ${name} failed: ${text}`);
  }
  if (result.structuredContent !== undefined) {
    return result.structuredContent as Record<string, unknown>;
  }
  const text = (result.content ?? []).find((c) => c.type === "text")?.text;
  return typeof text === "string" ? (JSON.parse(text) as Record<string, unknown>) : {};
}

// ── lookup 해석 ──────────────────────────────────────────────────────────────

export function parseLookup(lookup: string): { doc?: string; node?: string } {
  if (lookup.startsWith(DOC_PREFIX)) return { doc: lookup.slice(DOC_PREFIX.length) };
  if (lookup.startsWith(NODE_PREFIX)) return { node: lookup.slice(NODE_PREFIX.length) };
  if (/^[a-z][a-z0-9_-]*:/.test(lookup)) return { node: lookup };
  return { doc: lookup };
}

function sliceLines(
  content: string,
  fromLine?: number,
  lineCount?: number,
): { content: string; fromLine: number; lineCount: number } {
  const all = content.split("\n");
  const from = Math.max(1, fromLine ?? 1);
  const rows = all.slice(from - 1, lineCount != null ? from - 1 + lineCount : undefined);
  return { content: rows.join("\n"), fromLine: from, lineCount: rows.length };
}

// ── 노드 렌더링 (인용 게이트 시맨틱) ─────────────────────────────────────────

type GraphNode = {
  id: string;
  label?: string;
  kind?: string;
  domain?: string;
  one_liner?: string;
  props?: Record<string, unknown>;
  tags?: string[];
  ts?: string;
};

type GraphEdge = {
  source: string;
  target: string;
  type: string;
  evidence?: string;
  confidence?: number;
};

export function renderNode(
  seedId: string,
  graph: { nodes?: GraphNode[]; edges?: GraphEdge[] },
): string {
  const nodes = new Map((graph.nodes ?? []).map((n) => [n.id, n]));
  const seed = nodes.get(seedId);
  const lines: string[] = [];
  const head = seed?.label ?? seedId;
  const meta = [seed?.kind, seed?.domain].filter(Boolean).join(", ");
  lines.push(meta ? `${head} (${meta})` : head);
  if (seed?.one_liner) lines.push(seed.one_liner);
  for (const [k, v] of Object.entries(seed?.props ?? {})) {
    lines.push(`${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`);
  }
  if (seed?.tags?.length) lines.push(`tags: ${seed.tags.join(", ")}`);
  const edges = graph.edges ?? [];
  if (edges.length) {
    lines.push("", "relations:");
    for (const e of edges) {
      const outbound = e.source === seedId;
      const otherId = outbound ? e.target : e.source;
      const other = nodes.get(otherId);
      const arrow = outbound ? "->" : "<-";
      const label = other?.label ? ` "${other.label}"` : "";
      const sourced = e.evidence ? `evidence: "${e.evidence}"` : "unsourced";
      lines.push(`- ${e.type} ${arrow} ${otherId}${label} [${sourced}]`);
    }
  }
  lines.push("", `citation: ${seedId}${seed?.ts ? ` (updated ${seed.ts})` : ""}`);
  return lines.join("\n");
}

// ── 검색·읽기 본체 ───────────────────────────────────────────────────────────

export type CorpusSearchInput = Parameters<MemoryCorpusSupplement["search"]>[0];
export type CorpusGetInput = Parameters<MemoryCorpusSupplement["get"]>[0];

export async function searchCorpus(
  o: HubConnection,
  input: CorpusSearchInput,
  defaultLimit: number,
): Promise<MemoryCorpusSearchResult[]> {
  const limit = Math.min(input.maxResults ?? defaultLimit, HUB_SEARCH_LIMIT_MAX);
  const temporalArgs = Object.fromEntries(
    ["mode", "historical", "as_of", "known_at"].flatMap((key) => {
      const value = input[key as keyof typeof input];
      return value === undefined ? [] : [[key, value]];
    }),
  );
  const r = (await callTool(o, "vinc_search", { query: input.query, limit, ...temporalArgs })) as {
    rows?: Array<{ id?: string; doc_id?: string; score?: number; snippet?: string; temporal?: Record<string, unknown> }>;
    node_hits?: Array<{
      id?: string;
      title?: string;
      kind?: string;
      domain?: string;
      rrf_score?: number;
      temporal?: Record<string, unknown>;
    }>;
  };
  const out: MemoryCorpusSearchResult[] = [];
  for (const row of r.rows ?? []) {
    if (!row?.doc_id) continue;
    out.push({
      corpus: CORPUS,
      path: DOC_PREFIX + row.doc_id,
      kind: "document",
      score: row.score ?? 0,
      snippet: row.snippet ?? "",
      id: row.id,
      citation: row.doc_id,
      provenanceLabel: "vinc:doc",
      sourceType: "vinc-doc",
      ...(row.temporal ? { temporal: row.temporal } : {}),
    });
  }
  for (const hit of r.node_hits ?? []) {
    if (!hit?.id) continue;
    const meta = [hit.kind ?? "node", hit.domain].filter(Boolean).join(", ");
    out.push({
      corpus: CORPUS,
      path: NODE_PREFIX + hit.id,
      title: hit.title,
      kind: hit.kind,
      score: hit.rrf_score ?? 0,
      snippet: `${hit.title ?? hit.id} (${meta})`,
      id: hit.id,
      citation: hit.id,
      provenanceLabel: "vinc:node",
      sourceType: "vinc-node",
      ...(hit.temporal ? { temporal: hit.temporal } : {}),
    });
  }
  return out.slice(0, limit);
}

export async function getCorpus(o: HubConnection, input: CorpusGetInput): Promise<MemoryCorpusGetResult | null> {
  const { doc, node } = parseLookup(input.lookup);
  if (doc) {
    const r = (await callTool(o, "vinc_doc_get", { doc_id: doc })) as {
      text?: string;
      title?: string;
      updated_at?: string;
      temporal?: Record<string, unknown>;
    };
    if (typeof r.text !== "string") return null;
    return {
      corpus: CORPUS,
      path: DOC_PREFIX + doc,
      title: r.title,
      kind: "document",
      id: doc,
      updatedAt: r.updated_at,
      provenanceLabel: "vinc:doc",
      sourceType: "vinc-doc",
      ...sliceLines(r.text, input.fromLine, input.lineCount),
      ...(r.temporal ? { temporal: r.temporal } : {}),
    };
  }
  const seedId = node as string;
  const r = (await callTool(o, "vinc_graph", { seed_id: seedId, depth: 1 })) as {
    found?: boolean;
    nodes?: GraphNode[];
    edges?: GraphEdge[];
  };
  if (!r.found) return null;
  const seed = (r.nodes ?? []).find((n) => n.id === seedId);
  return {
    corpus: CORPUS,
    path: NODE_PREFIX + seedId,
    title: seed?.label,
    kind: seed?.kind,
    id: seedId,
    updatedAt: seed?.ts,
    provenanceLabel: "vinc:node",
    sourceType: "vinc-node",
    ...sliceLines(renderNode(seedId, r), input.fromLine, input.lineCount),
  };
}

// ── supplement 본체 ──────────────────────────────────────────────────────────

export function createVincCorpusSupplement(options: VincSupplementOptions): MemoryCorpusSupplement {
  const o = hubConnection(options);
  const defaultLimit = options.maxResults ?? 8;
  const log = options.log;

  return {
    async search(input) {
      try {
        return await searchCorpus(o, input, defaultLimit);
      } catch (err) {
        log?.warn(`vinc corpus search failed: ${String(err)}`);
        return [];
      }
    },

    async get(input) {
      try {
        return await getCorpus(o, input);
      } catch (err) {
        log?.warn(`vinc corpus get failed: ${String(err)}`);
        return null;
      }
    },
  };
}
