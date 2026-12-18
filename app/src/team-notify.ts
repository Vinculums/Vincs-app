export type NotifyStatus = { on: boolean; channels: number | null; failing: number | null };

export type NotifyCopy = {
  notifyOn: (channels: number, failing: number) => string;
  notifyOff: string;
  notifyUnknown: string;
};

export const TEAM_PAGE = "https://vincs.io/account/";

export function readNotifyStatus(raw: unknown): NotifyStatus | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.on !== "boolean") return null;
  const count = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v >= 0 ? Math.floor(v) : null);
  return { on: r.on, channels: count(r.channels), failing: count(r.failing) };
}

export function notifyLine(status: NotifyStatus | null, copy: NotifyCopy): string {
  if (!status) return copy.notifyUnknown;
  if (!status.on) return copy.notifyOff;
  return copy.notifyOn(status.channels ?? 0, status.failing ?? 0);
}

export function teamNotifyPage(team: string): string {
  return `${TEAM_PAGE}?space=${encodeURIComponent(team)}&tab=settings#notifications`;
}
