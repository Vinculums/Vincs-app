export type TimeState = "notyet" | "alive" | "ending" | "ended" | "unknown";
export type TimeBasis = "valid";
export interface Timed { ct?: string; vf?: string; vu?: string }

const day = (s: string | undefined) => { const v = String(s || ""); return !v ? "" : v.length === 4 ? v + "-01-01" : v.length === 7 ? v + "-01" : v.slice(0, 10); };
const pad = (n: number) => String(n).padStart(2, "0");
export const localDay = (d: Date = new Date()) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

export function timeState(n: Timed, asOf: string, basis: TimeBasis = "valid"): TimeState {
  if (basis !== "valid" || !asOf) return "unknown";
  const f = day(n.vf), u = day(n.vu);
  if (f && f > asOf) return "notyet";
  if (u) return u <= asOf ? "ended" : "ending";
  return "alive";
}

export function isRecent(n: Timed, asOf: string, days = 7): boolean {
  const w = day(n.ct || n.vf);
  if (!w || !asOf) return false;
  const gap = (Date.parse(asOf) - Date.parse(w)) / 864e5;
  return gap >= 0 && gap <= days;
}
