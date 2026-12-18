import { api, cfg } from "./api";
import { COPY } from "./copy";
import { armsNotice } from "./components";
import { entityPanel, entityPanelHTML, esc, localOf, type EntityBrief, type TypeRowLite } from "./entity-force";
import { typesHash } from "./types-model";
import { localDay } from "./view-time-state";

let typeCache: { key: string; rows: Promise<TypeRowLite[]> } | null = null;

function typeRows(): Promise<TypeRowLite[]> {
  const key = `${cfg.owner}|${cfg.team || ""}`;
  if (typeCache?.key !== key) {
    const rows = api.typeExport("json").then((d: any) => (Array.isArray(d?.types) ? d.types : []) as TypeRowLite[])
      .catch(() => { if (typeCache?.key === key) typeCache = null; return [] as TypeRowLite[]; });
    typeCache = { key, rows };
  }
  return typeCache.rows;
}

const BRIEF_TTL = 15_000;
const briefs = new Map<string, { at: number; brief: Promise<EntityBrief | null> }>();

export function entityBrief(id: string, asOf: string = localDay(new Date()), now = Date.now()): Promise<EntityBrief | null> {
  const key = `${cfg.owner}|${cfg.team || ""}|${id}|${asOf}`, hit = briefs.get(key);
  if (hit && now - hit.at < BRIEF_TTL) return hit.brief;
  for (const [k, v] of briefs) if (now - v.at >= BRIEF_TTL) briefs.delete(k);
  const brief = (api.brief(id, 1, { as_of: asOf }) as Promise<EntityBrief | null>).catch(() => { briefs.delete(key); return null; });
  briefs.set(key, { at: now, brief });
  return brief;
}

export const typeHref = (id: string, rows: TypeRowLite[] = []): string =>
  typesHash(rows.find((r) => r.id === id)?.name || localOf(id));

export async function drawEntityPanel(box: HTMLElement, id: string): Promise<void> {
  const C = COPY.ui.entity;
  const token = String(Number(box.dataset.ef || "0") + 1);
  box.dataset.ef = token;
  box.innerHTML = `<p class="hint">${esc(C.loading)}</p>`;
  const [brief, rows] = await Promise.all([
    entityBrief(id), typeRows()]);
  if (box.dataset.ef !== token || !box.isConnected) return;
  if (!brief) { box.innerHTML = `<p class="hint">${esc(C.fail)}</p>`; return; }
  const note = armsNotice(brief);
  box.innerHTML = entityPanelHTML(entityPanel({ ...brief, node: brief.node?.id ? brief.node : { id } }, rows),
    C, (t) => typeHref(t, rows)) + (note ? `<p class="hint ef-arms">${esc(note.text)}</p>` : "");
}
