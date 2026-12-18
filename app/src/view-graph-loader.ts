import { api, viewAccess, viewScope, WEB, type GraphNode, type GraphEdge } from "./api";
import { viewSessionCache } from "./view-session-cache";
import { graphReadPlan } from "./view-graph-read";
import { withoutAgentKnowledge } from "./graph-hide";

type RawGraph = { executed: boolean; nodes?: GraphNode[]; edges?: GraphEdge[]; topicEdges?: GraphEdge[];
  marker?: string };
type FetchedGraph = RawGraph & { stale?: boolean };

type GraphLoaderContext = {
  mountScope: ReturnType<typeof viewScope>;
  accessJob: AbortController;
  firstAccess: Promise<{ session: string; revision: string } | null>;
  seq(): number;
  alive(): boolean;
};

type RetainedRef = { session: string; revision: string; key: string };

export function withoutRetiredPages<T extends { nodes?: GraphNode[]; edges?: GraphEdge[] }>(graph: T): T {
  const gone = new Set<string>();
  for (const n of graph.nodes || []) {
    const props = (n as { props?: { status?: unknown; doc_id?: unknown } }).props;
    if (props?.status !== "retired") continue;
    gone.add(n.id);
    if (typeof props.doc_id === "string" && props.doc_id) gone.add(`concept:doc.${props.doc_id}`);
  }
  if (!gone.size) return graph;
  return { ...graph, nodes: graph.nodes?.filter(n => !gone.has(n.id)),
    edges: graph.edges?.filter(e => !gone.has(e.source) && !gone.has(e.target)) };
}

export function createGraphLoader(ctx: GraphLoaderContext) {
  let readScopeKey: string | undefined;
  let graphReadJob: AbortController | undefined;
  let firstAccessUsed = false;

  const loader = {
    retained: undefined as RetainedRef | undefined,
    get scopeKey() { return readScopeKey; },

    abort() { graphReadJob?.abort(); },
    reset() { viewSessionCache.clear(); },

    async fetchGraph(scope: { domains?: string[] }): Promise<FetchedGraph> {
      const { scopeKey, options } = graphReadPlan(scope.domains || []);
      const mySeq = ctx.seq();
      const live = () => mySeq === ctx.seq() && ctx.alive() && ctx.mountScope.key === viewScope().key;
      const start = performance.now();
      let res: RawGraph | undefined;
      let cached: RawGraph | undefined;
      const canRetain = WEB;
      const access = canRetain
        ? (firstAccessUsed ? viewAccess(ctx.mountScope, ctx.accessJob.signal).catch(() => null) : ctx.firstAccess)
        : Promise.resolve(null);
      firstAccessUsed = true;
      const early = canRetain && !viewSessionCache.count && !viewSessionCache.hasBookmark;
      const grant = canRetain && !early ? await access : null;
      if (!live()) return { executed: false, stale: true };
      if (grant) {
        viewSessionCache.activate(grant.session, grant.revision);
        cached = viewSessionCache.get(grant.session, scopeKey, grant.revision);
        if (cached) loader.retained = { ...grant, key: scopeKey };
      } else if (canRetain && !early && viewSessionCache.count) viewSessionCache.clear();
      const generation = viewSessionCache.generation;
      graphReadJob?.abort();
      const readJob = graphReadJob = new AbortController();
      const capturedScope = { team: ctx.mountScope.team || null };
      try {
        res = cached || await api.graphRead(ctx.mountScope.owner, options, capturedScope, readJob.signal);
      } catch (failure) {
        const cancelled = readJob.signal.aborted;
        readJob.abort();
        if (cancelled || !live()) return { executed: false, stale: true };
        console.error(`View graph read failed ${JSON.stringify({ elapsedMs: Math.round(performance.now() - start),
          status: Number((failure as { status?: number }).status) || 0 })}`);
        throw failure;
      }
      console.info(`View graph read ${JSON.stringify({ elapsedMs: Math.round(performance.now() - start), cached: !!cached,
        executed: !!res?.executed, nodes: res?.nodes?.length || 0, edges: res?.edges?.length || 0 })}`);
      if (!live()) return { executed: false, stale: true };
      if (res?.executed && String(ctx.mountScope.team || "").startsWith("community:")) res = withoutRetiredPages(res);
      if (res?.executed) res = withoutAgentKnowledge(res);
      readScopeKey = scopeKey;
      if (!res) return { executed: false };
      const held = res;
      if (canRetain && !cached && held.executed) void access.then(async before => {
        if (!before || ctx.accessJob.signal.aborted || generation !== viewSessionCache.generation) return;
        const label = early ? held.marker : before.revision;
        if (typeof label !== "string" || !label) return;
        const after = await viewAccess(ctx.mountScope, ctx.accessJob.signal).catch(() => null);
        if (!after || before.session !== after.session || after.revision !== label
            || !live() || generation !== viewSessionCache.generation) return;
        const ticket = viewSessionCache.activate(before.session, label);
        if (viewSessionCache.put(before.session, scopeKey, label, held, ticket))
          loader.retained = { session: before.session, revision: label, key: scopeKey };
      });
      return held;
    },
  };
  return loader;
}
