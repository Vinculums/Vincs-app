import type { StageCounts } from "./packchunks";

export type DataMode = "account" | "local";

export type Scope = { team: string | null };

export type SearchOptions = { mode?: "general" | "current" | "historical";
  historical?: boolean; as_of?: string; known_at?: string };

export type StorageLocation =
  | { kind: "account" }
  | { kind: "folder"; path: string | null }
  | { kind: "database"; engine: "neo4j"; uri: string; database: string; user: string;
      secret_ref: string };
export type StorageConfig = {
  executed: boolean; mode: DataMode | null; mode_chosen: boolean;
  data_path: string | null; data_file: string | null;
  default_folder: string; suggested_folder: string; pinned: boolean;
  restart_needed: boolean; store_open: boolean;
  location: StorageLocation | null; location_error: string | null;
  engine: string | null;
};
export type FolderCheck = {
  path: string; ok: boolean; exists: boolean; has_store: boolean; store_bytes: number;
  writable: boolean; synced: string | null; network: boolean; risks: string[];
  problem: string | null;
};
export type ConnectionCheck = {
  ok: boolean; problem: string | null; detail: string | null;
  reachable: boolean; auth_ok: boolean;
  server_version: string | null; edition: string | null; version_supported: boolean | null;
  write_permission: boolean | null; latency_ms: number | null;
  vinc_schema_version: number | null; vinc_counts: { nodes: number; docs: number };
  foreign_labels: { count: number; names: string[]; nodes: number };
  writer_lease: { holder: string; active: boolean } | null;
  risks: string[];
};
export type DatabaseConnect = { uri: string; database: string; user: string; password: string };

export type TimeBasis = "recorded" | "content";

export type GraphNode = {
  id: string; label: string; domain: string; degree: number;
  kind?: string;
  topic_description?: boolean;
  domain2?: string;
  ts?: string;
  content_ts?: string;
  x?: number; y?: number; z?: number;
  x2?: number; y2?: number;
  valid_from?: string; valid_until?: string;
  props?: Record<string, unknown> | null;
  types?: string[];
  recorded_at?: string;
};
export type GraphEdge = {
  id?: string;
  source: string; target: string; type: string; cross_domain: boolean;
  role?: string;
  confidence?: number;
  evidence?: string;
  presentation?: boolean;
};
type NodeLink = {
  id: string; title: string; domain: string; type: string;
  dir: "out" | "in" | "att";
  evidence: boolean;
  confidence: number;
  evidence_text?: string;
  valid_from?: string; valid_until?: string;
  temporal?: { created_at?: string | null; valid_from?: string | null; valid_until?: string | null;
               superseded_by?: string | null } | null;
};
export type NodeLinks = {
  degree: number; out: number; in: number; attached: number;
  items: NodeLink[]; truncated: boolean; executed: boolean;
};
export type TopicDescription = {
  executed: boolean; status: "ok" | "query_failed" | "unavailable" | "invalid_request" | "conflict" | "unconfirmed";
  text?: string; content_hash?: string; exists?: boolean; doc_id?: string;
  write_may_have_applied?: boolean;
};
export type TopicDetail = {
  description?: TopicDescription;
  path: string;
  parent: { id: string; title: string; domain: string } | null;
  child_topics: number; direct_nodes: number; subtree_nodes: number; descendant_nodes: number;
  structure: { total: number; offset: number; truncated: boolean; next_offset?: number;
    items: { rel: "PARENT_OF" | "IN_DOMAIN"; id: string; title: string; domain: string }[] };
  consistency?: { status: "membership_drift"; column_direct_nodes: number };
};
export type NodeContext = {
  executed: boolean; title?: string; one_liner?: string; arm?: string; note?: string;
  error?: string; status?: "ok" | "query_failed" | "unavailable" | "unsupported_kind";
  found?: boolean; props?: Record<string, unknown>; node_kind?: string; rev?: number; domain?: string;
  excerpts?: { doc_id: string; doc_title: string; section: string; excerpt: string; method: string }[];
  links?: NodeLinks; topic?: TopicDetail;
  temporal?: { created_at?: string | null; valid_from?: string | null; valid_until?: string | null;
               superseded_by?: string | null; validity?: string } | null;
};
export type TieSuggestion = {
  id: string; title: string; domain: string; shared_tags: string[];
  score?: number; reason?: string; shared_neighbors?: string[];
};
export type SuggestTies = {
  executed: boolean; node?: string; found?: boolean; suggestions?: TieSuggestion[];
  total?: number; truncated?: boolean; error?: string;
};
type NavDoc = {
  doc_id: string; title: string; updated_at: string;
  node_id: string; node_title: string; depth: number;
  valid_until?: string;
};

export type NavNode = { id: string; title: string; kind: string; depth: number };
export type NavGroup = { domain: string; concepts: number; count?: number;
                         docs: NavDoc[]; nodes?: NavNode[] };
export type NavTreeRes = {
  executed: boolean; note?: string;
  domains?: NavGroup[];
  unfiled?: { doc_id: string; title: string; updated_at: string; valid_until?: string }[];
  counts?: { domains: number; docs: number; unfiled: number;
             kinds?: Record<string, number>; kind?: string };
};

export type PackProgress = { total: StageCounts; done: StageCounts };

export type DeleteGuard = { operation_id: string; preview_digest?: string };

export type ConventionsPolicy = "retain" | "move_original";
export type ConversionCheck = { ready: boolean; topic: string; fingerprint?: string;
  conventions?: { policy: ConventionsPolicy; documents: number; personal_defaults_after_move: boolean };
  retained_personal_history?: Record<string, number>;
  preserved_references?: { external_references?: number; external_attachments?: number };
  document_ownership?: Record<string, number>;
  document_missing_evidence?: Record<string, number>;
  inventory_state?: "pending" | "done" | "failed" | "stale" | "unknown" | "busy";
  inventory_ticket?: string;
  counts_known?: boolean; counts: Record<string, number> | null; documents: number | null; blockers: string[] };
export type ConversionRun = { id: string; topic: string; name: string; team: string;
  conventionsPolicy?: ConventionsPolicy;
  progress?: { status: string; phase?: string; batches?: number; durable_generation?: number;
    retained_personal_history?: Record<string, number> };
  state: "prepared" | "committing" | "graph_committed" | "active" | "cancelled" };
