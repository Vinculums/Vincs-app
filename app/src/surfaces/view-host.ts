import type { GraphEdge, GraphNode, NodeContext } from "../api";
import type { Entry } from "../nav-state";

export type N3 = {
  id: string; label: string; domain?: string; degree?: number;
  kind?: string;
  gateway?: boolean; focus?: boolean;
  ts?: string; historical?: boolean; conflict?: boolean;
  x?: number; y?: number; z?: number;
};

export interface ViewHost {
  readonly detail: HTMLElement;
  reloadNode(nd: N3): Promise<void>;
  isLive(): boolean;
  dropPick(): void;
  closeRail(): void;
  closePanel(): void;
  openPanel(): void;
  go(entry: Entry): Promise<boolean>;
  openEdgeDetail(e: { id?: string; source: string; target: string; type: string;
                      srcTitle?: string; dstTitle?: string }): Promise<void>;
  homeCardPos(): { x: number; y: number };
  topicColour(domain: string): string | undefined;
  canBack(): boolean;
  back(): void;
  wireDetailBack(scope: HTMLElement): void;
  lastNode(): N3 | null;
  focusedId(): string;
  nodeContextOnce(id: string): Promise<NodeContext>;
  dropNodeContext(): void;
  showLevel(opts?: { keepPanel?: boolean; keepCamera?: boolean }): Promise<void>;
  afterDelete(): void;
  openRail(): number;
  openInlineRail?: (target: HTMLElement) => number;
  railHeadHTML(caption: string): string;
  wireRailHead(): void;
  curNodes(): GraphNode[];
  curEdges(): GraphEdge[];
  railRevision(): number;
  railFull(): boolean;
  railAskCounts(): ((deg: number, docs: number) => void) | null;
  dropRailAskCounts(): void;
  openDoc(docId: string, nodeId?: string): void;
  noteTitle(id: string, title: string): void;
}
