export interface PopRoom { btnTop: number; btnBottom: number; areaTop: number; areaBottom: number; need: number; gap?: number; offset?: number }
export interface PopPlace { up: boolean; edge: number; max: number }

export function popVertical(o: PopRoom): PopPlace {
  const gap = o.gap ?? 8, off = o.offset ?? 6;
  const downTop = Math.round(o.btnBottom + off), upBottom = Math.round(o.btnTop - off);
  const below = o.areaBottom - gap - downTop, above = upBottom - (o.areaTop + gap);
  const up = below < o.need && above > below;
  return { up, edge: up ? upBottom : downTop, max: Math.max(1, Math.round(up ? above : below)) };
}
