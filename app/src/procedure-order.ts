import { api, cfg, isWriteConflict } from "./api";
import { COPY } from "./copy";
import { confirmDestructive, esc } from "./components";
import { buildAgentRoster } from "./agent-roster";
import { rolesSaved } from "./role-sync";

export interface Side { id: string; rev: number; procedures: string[] }
export interface ProcRow { id: string; title: string; rev: number }

const PROC = "concept:procedure-";
const idsOf = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

export function reorderIds(ids: string[], from: number, to: number): string[] {
  const out = ids.slice();
  if (from < 0 || from >= out.length || to < 0 || to >= out.length || from === to) return out;
  const [x] = out.splice(from, 1);
  out.splice(to, 0, x);
  return out;
}

export function orderFragment(owner: string, agent: Side, ids: string[]) {
  return { owner, nodes: [{ id: agent.id, type: "concept", props_patch: { procedures: ids }, expected_rev: agent.rev }], edges: [] };
}

export function moveFragment(owner: string, proc: { id: string; rev: number }, from: Side, to: Side) {
  return { owner, edges: [], nodes: [
    { id: from.id, type: "concept", props_patch: { procedures: from.procedures.filter((p) => p !== proc.id) }, expected_rev: from.rev },
    { id: to.id, type: "concept", props_patch: { procedures: [...to.procedures.filter((p) => p !== proc.id), proc.id] }, expected_rev: to.rev },
    { id: proc.id, type: "concept", props_patch: { agent: to.id }, expected_rev: proc.rev },
  ] };
}

export interface OrderCtx {
  agentId: string; readOnly: boolean;
  onAgentChanged: (fresh: { props: Record<string, unknown>; rev: number }) => void;
}

export function mountProcedureOrder(host: HTMLElement, ctx: OrderCtx): void {
  const C = COPY.ui.procOrder;
  let agent: Side = { id: ctx.agentId, rev: 0, procedures: [] };
  let rows: ProcRow[] = [];
  let others: { id: string; title: string }[] = [];
  let dragFrom = -1;
  const status = (s: string) => { const x = host.querySelector(".po-status"); if (x) x.textContent = s; };
  const paint = (note = "") => {
    const dis = ctx.readOnly ? " disabled" : "";
    const pick = others.length ? `<select class="po-to" aria-label="${esc(C.moveTo)}"${dis}>${others.map((a) => `<option value="${esc(a.id)}">${esc(a.title)}</option>`).join("")}</select>` : "";
    host.innerHTML = `<div class="pe-field po"><span class="pe-label">${esc(C.title)}</span>${ctx.readOnly ? "" : `<p class="hint">${esc(C.hint)}</p>`}
      ${rows.length ? `<ol class="po-list">${rows.map((r, i) => `<li class="po-row" data-i="${i}" data-id="${esc(r.id)}"${ctx.readOnly ? "" : ` draggable="true"`}>
        <span class="po-name">${esc(r.title)}</span>${ctx.readOnly ? "" : `<span class="po-acts">
        <button type="button" class="btn btn-quiet" data-po="up" aria-label="${esc(C.up)}"${i ? "" : " disabled"}>↑</button>
        <button type="button" class="btn btn-quiet" data-po="down" aria-label="${esc(C.down)}"${i < rows.length - 1 ? "" : " disabled"}>↓</button>
        ${pick}${pick ? `<button type="button" class="btn" data-po="move">${esc(C.move)}</button>` : ""}
        <button type="button" class="btn btn-quiet" data-po="delete">${esc(C.remove)}</button></span>`}</li>`).join("")}</ol>` : `<p class="hint">${esc(C.none)}</p>`}
      <p class="po-status hint" role="status">${esc(note)}</p></div>`;
  };
  const load = async () => {
    const [node, read, roster] = await Promise.all([
      api.nodeContext(cfg.owner, ctx.agentId, 1).catch(() => null),
      api.role(cfg.owner, ctx.agentId, true).catch(() => null),
      api.roleRoster(cfg.owner).then(buildAgentRoster).catch(() => []),
    ]);
    if (node?.executed) {
      agent = { id: ctx.agentId, rev: Number(node.rev ?? 0), procedures: idsOf(node.props?.procedures) };
      ctx.onAgentChanged({ props: (node.props || {}) as Record<string, unknown>, rev: agent.rev });
    }
    const known = new Map<string, ProcRow>((read?.executed && Array.isArray(read.procedures) ? read.procedures : [])
      .map((p: any) => [String(p.id), { id: String(p.id), title: String(p.title || p.id), rev: Number(p.rev ?? 0) }]));
    rows = agent.procedures.filter((p) => p.startsWith(PROC) && known.has(p)).map((p) => known.get(p)!);
    others = (roster as { id: string; title: string }[]).filter((a) => a.id !== ctx.agentId).map((a) => ({ id: a.id, title: a.title }));
  };
  const write = async (fragment: unknown, done: string) => {
    status(C.saving);
    let res: any;
    try { res = await api.ingestFragment(fragment); } catch (e) { res = { executed: false, error: String(e) }; }
    if (isWriteConflict(res) || /rev|conflict/i.test(String(res?.error || ""))) { status(C.stale); return false; }
    if (res?.executed === false) { status(C.fail); return false; }
    rolesSaved();
    await load();
    paint(done);
    return true;
  };
  const sideOf = async (id: string): Promise<Side | null> => {
    const n: any = await api.nodeContext(cfg.owner, id, 1).catch(() => null);
    return n?.executed ? { id, rev: Number(n.rev ?? 0), procedures: idsOf(n.props?.procedures) } : null;
  };
  const reorder = (from: number, to: number) => {
    const ids = reorderIds(rows.map((r) => r.id), from, to);
    const rest = agent.procedures.filter((p) => !ids.includes(p));
    return write(orderFragment(cfg.owner, agent, [...ids, ...rest]), C.saved);
  };
  host.addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLElement>("[data-po]");
    const li = b?.closest<HTMLElement>(".po-row");
    if (!b || !li || ctx.readOnly) return;
    const i = Number(li.dataset.i), row = rows[i];
    if (!row) return;
    const act = b.dataset.po;
    if (act === "up") void reorder(i, i - 1);
    else if (act === "down") void reorder(i, i + 1);
    else if (act === "move") {
      const to = li.querySelector<HTMLSelectElement>(".po-to")?.value || "";
      if (!to) return;
      void sideOf(to).then((side) => { if (side) void write(moveFragment(cfg.owner, row, agent, side), C.saved); else status(C.fail); });
    } else if (act === "delete") {
      void (async () => {
        if (!await confirmDestructive(esc(C.askDelete(row.title)), C.remove, C.cancel)) return;
        if (!await write(orderFragment(cfg.owner, agent, agent.procedures.filter((p) => p !== row.id)), C.saved)) return;
        try {
          const res = await api.deleteNode(cfg.owner, row.id, await api.previewDeleteNode(cfg.owner, row.id));
          if (res?.executed === false) status(C.fail);
        } catch { status(C.fail); }
      })();
    }
  });
  host.addEventListener("dragstart", (e) => {
    const li = (e.target as HTMLElement).closest?.<HTMLElement>(".po-row");
    if (!li || ctx.readOnly) return;
    dragFrom = Number(li.dataset.i);
    e.dataTransfer?.setData("text/plain", li.dataset.id || "");
  });
  host.addEventListener("dragover", (e) => { if (dragFrom >= 0 && (e.target as HTMLElement).closest?.(".po-row")) e.preventDefault(); });
  host.addEventListener("drop", (e) => {
    const li = (e.target as HTMLElement).closest?.<HTMLElement>(".po-row");
    const from = dragFrom; dragFrom = -1;
    if (!li || from < 0) return;
    e.preventDefault();
    const to = Number(li.dataset.i);
    if (to !== from) void reorder(from, to);
  });
  host.addEventListener("dragend", () => { dragFrom = -1; });
  paint();
  void load().then(() => { if (host.isConnected) paint(); });
}
