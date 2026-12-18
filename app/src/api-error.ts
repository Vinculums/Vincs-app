export type AccountFailureKind = "signIn" | "teamKey" | "unreachable" | "other";

export class ApiError extends Error {
  status: number;
  code: string | undefined;
  account?: AccountFailureKind;
  storeDown?: boolean;
  reason?: string;
  body?: unknown;

  constructor(message: string, init: { status: number; code?: string; account?: AccountFailureKind;
                                       storeDown?: boolean; reason?: string; body?: unknown }) {
    super(message);
    this.status = init.status;
    this.code = init.code;
    if (init.account !== undefined) this.account = init.account;
    if (init.storeDown !== undefined) this.storeDown = init.storeDown;
    if (init.reason !== undefined) this.reason = init.reason;
    if (init.body !== undefined) this.body = init.body;
  }
}

export function parseEnvelope(b: unknown): { code: string; detail: string; reason: string } {
  const e = (b as { error?: unknown } | null | undefined)?.error as
    { code?: unknown; message?: unknown; reason?: unknown; extra?: { reason?: unknown } } | string | null | undefined;
  const code = typeof e === "object" ? String(e?.code || "") : String(e || "");
  const detail = typeof e === "object" ? String(e?.message || code) : code;
  const reason = typeof e === "object" ? String(e?.extra?.reason || e?.reason || "") : "";
  return { code, detail, reason };
}

export function localFailure(status: number, text: string): ApiError {
  let parsed: unknown;
  let json = false;
  try { parsed = JSON.parse(text); json = true; } catch {} // catch-allow: non-JSON error body handled via json flag below
  const raw = (b: unknown) => {
    const e = (b as { error?: unknown } | null | undefined)?.error as { code?: unknown } | string | null | undefined;
    return (typeof e === "object" ? e?.code : e) as string | undefined;
  };
  if (status === 503) {
    const b = (json ? parsed : {}) as { open_error?: unknown; error?: unknown } | null;
    return new ApiError(String(b?.open_error || b?.error || "no reachable store"),
      { status, storeDown: true, reason: String(b?.open_error || ""), code: raw(b) });
  }
  return new ApiError(`${status} ${text}`, json ? { status, code: raw(parsed), body: parsed } : { status });
}
