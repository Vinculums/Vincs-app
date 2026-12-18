import { COPY } from "../copy";
import { esc } from "../components";

export type EmptyKind = "scoped" | "connect" | "invite";
export const emptyKind = (scoped: boolean, docs: number): EmptyKind => (scoped ? "scoped" : docs > 0 ? "invite" : "connect");
export const hasNodes = (nodes: readonly { topic_description?: boolean }[] | undefined): boolean => !!nodes?.some((n) => !n.topic_description);

export function arrivedHTML(): string {
  const C = COPY.ui.dial;
  return `<p class="hint dial-arrived" role="status" data-view-arrived>${esc(C.nodesArrived)} · <button class="btn" type="button" data-view-arrived-go>${esc(C.viewGraph)}</button></p>`;
}
