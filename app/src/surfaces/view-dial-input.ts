export const WHEEL_MOUSE = 50;
export const WHEEL_ACC = 40;
export const WHEEL_GAP = 45;
export const DRAG_BOUNDARY = 64;
export const DRAG_WORK = 28;
export const DRAG_DATA = 26;

export interface WheelGate { acc: number; last: number }
export type Gates = Readonly<Record<string, WheelGate>>;
export type Step = -1 | 0 | 1;

export const wheelPx = (deltaY: number, deltaMode = 0): number => deltaY * (deltaMode === 1 ? 33 : deltaMode === 2 ? 400 : 1);
const sign = (x: number): Step => (x > 0 ? 1 : x < 0 ? -1 : 0);

export function wheelStep(gates: Gates, key: string, deltaY: number, deltaMode: number, now: number): { gates: Gates; step: Step } {
  const dy = wheelPx(deltaY, deltaMode), g = gates[key] || { acc: 0, last: -Infinity };
  if (Math.abs(dy) >= WHEEL_MOUSE) return { gates: { ...gates, [key]: { acc: 0, last: now } }, step: sign(dy) };
  const acc = g.acc + dy;
  if (Math.abs(acc) >= WHEEL_ACC && now - g.last > WHEEL_GAP) return { gates: { ...gates, [key]: { acc: 0, last: now } }, step: sign(acc) };
  return { gates: { ...gates, [key]: { acc, last: g.last } }, step: 0 };
}

export function boundaryDrag(dy: number, done: number): { done: number; step: Step } {
  const n = Math.trunc(dy / DRAG_BOUNDARY) - done;
  return n ? { done: done + n, step: n > 0 ? -1 : 1 } : { done, step: 0 };
}
export const wingDrag = (t0: number, dy: number, len: number, data: boolean): number =>
  Math.max(0, Math.min(Math.max(0, len - 1), t0 - dy / (data ? DRAG_DATA : DRAG_WORK)));

export const pinchZoom = (z0: number, d0: number, d1: number, min = 1, max = 2.5): number =>
  d0 > 0 ? Math.max(min, Math.min(max, z0 * (d1 / d0))) : z0;

export type SwipeAxis = "x" | "y" | null;
export function swipeAxis(dx: number, dy: number, threshold = 8): SwipeAxis {
  if (Math.hypot(dx, dy) < threshold) return null;
  return Math.abs(dx) > Math.abs(dy) * 1.15 ? "x" : "y";
}
export function zoneScrollLeft(zone: "L" | "B" | "D", scrollWidth: number, clientWidth: number): number {
  const max = Math.max(0, scrollWidth - clientWidth);
  return zone === "L" ? 0 : zone === "B" ? Math.round(max / 2) : max;
}
export function nearestZone(scrollLeft: number, scrollWidth: number, clientWidth: number): "L" | "B" | "D" {
  const max = Math.max(1, scrollWidth - clientWidth), r = scrollLeft / max;
  return r < 1 / 3 ? "L" : r > 2 / 3 ? "D" : "B";
}

export type KeyMove = { by: Step } | { to: "first" | "last" } | null;
export function keyMove(key: string): KeyMove {
  if (key === "ArrowUp") return { by: -1 };
  if (key === "ArrowDown") return { by: 1 };
  if (key === "Home") return { to: "first" };
  if (key === "End") return { to: "last" };
  return null;
}

export const inBand = (y: number, cy: number, half: number): boolean => Math.abs(y - cy) <= half;

export function wheelCanScrollWing(
  k: string,
  pos: number,
  len: number,
  deltaY: number,
  overflowY: boolean,
  allOpen: boolean,
  slot: number,
): boolean {
  if (k === "B") return len > 1;
  if (len <= 1) return false;
  if (!overflowY) return true;
  if (allOpen && len <= slot) return false;
  if (deltaY < 0 && pos <= 0) return false;
  if (deltaY > 0 && pos >= len - 1) return false;
  return true;
}
