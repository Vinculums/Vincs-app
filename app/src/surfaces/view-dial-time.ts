import { timeState, type TimeBasis, type Timed } from "../view-time-state";

export type Range = [string, string] | null;
export interface RangeState { tsel: Range; bar: number | null }
export interface DialTime extends RangeState { asOf: string; basis: TimeBasis }
export interface TimedNode extends Timed { k?: string; ts?: string }

export const setRange = <S extends RangeState>(s: S, tsel: Range): S => ({ ...s, tsel });
export const inRange = (w: string, rg: Range): boolean => !rg || !w || (w >= rg[0] && w <= rg[1]);
const barDay = (days: string[], i: number, end: boolean): string => (i === 0 ? (end ? days[1] : "0000-01-01") : days[i]);
export const rangeOf = (days: string[], k: string): Range => (k === "all" ? null : [days[Math.max(1, days.length - +k)], days[days.length - 1]]);
export const barStart = <S extends RangeState>(s: S, days: string[], i: number): S => ({ ...s, bar: i, tsel: [barDay(days, i, false), barDay(days, i, true)] });
export function barMove<S extends RangeState>(s: S, days: string[], i: number): S {
  if (s.bar == null) return s; const a = Math.min(s.bar, i), b = Math.max(s.bar, i);
  return { ...s, tsel: [barDay(days, a, false), barDay(days, b, true)] };
}
export const barEnd = <S extends RangeState>(s: S): S => (s.bar == null ? s : { ...s, bar: null });

export const initialTime = (asOf: string): DialTime => ({ asOf, basis: "valid", tsel: null, bar: null });
const fullDay = (s: string) => (!s ? "" : s.length === 4 ? s + "-01-01" : s.length === 7 ? s + "-01" : s.slice(0, 10));
export const whenOf = (n: TimedNode, basis: TimeBasis = "valid"): string => (basis === "valid" ? fullDay(n.ct || n.vf || (n.k === "episode" ? n.ts || "" : "") || "") : "");

export function clipRange(rg: Range, asOf: string): Range {
  if (!rg || !asOf) return rg;
  if (rg[0] > asOf) return null;
  return rg[1] > asOf ? [rg[0], asOf] : rg;
}
export function setAsOf(s: DialTime, asOf: string): DialTime {
  return { ...s, asOf, tsel: clipRange(s.tsel, asOf) };
}
export const listed = (n: TimedNode, t: Pick<DialTime, "asOf" | "basis">): boolean => timeState(n, t.asOf, t.basis) !== "notyet";
export const ended = (n: TimedNode, t: Pick<DialTime, "asOf" | "basis">): boolean => timeState(n, t.asOf, t.basis) === "ended";
export function dimmed(n: TimedNode, t: DialTime, hub = false): boolean {
  if (hub) return false;
  const rg = clipRange(t.tsel, t.asOf), w = whenOf(n, t.basis);
  return !!rg && !!w && !inRange(w, rg);
}
export function timeDays(nodes: readonly TimedNode[], t: Pick<DialTime, "asOf" | "basis">, before: string): string[] {
  const ds = [...new Set(nodes.filter((n) => listed(n, t)).map((n) => whenOf(n, t.basis)).filter((d) => d && (!t.asOf || d <= t.asOf)))].sort();
  return [before, ...ds];
}
export function presetRange(nodes: readonly TimedNode[], t: Pick<DialTime, "asOf" | "basis">, k: string): Range {
  return rangeOf(timeDays(nodes, t, ""), k);
}
export function barCounts(nodes: readonly TimedNode[], t: Pick<DialTime, "asOf" | "basis">, days: string[], kindOf: (n: TimedNode) => string, off: readonly string[] = []): Record<string, number>[] {
  const at = new Map(days.map((d, i) => [d, i])), out = days.map((): Record<string, number> => ({}));
  for (const n of nodes) {
    if (!listed(n, t)) continue; const k = kindOf(n); if (off.includes(k)) continue;
    const w = whenOf(n, t.basis); if (!w) continue; const i = at.get(w) ?? (days.length > 1 && w < days[1] ? 0 : undefined);
    if (i != null) out[i][k] = (out[i][k] || 0) + 1;
  }
  return out;
}
