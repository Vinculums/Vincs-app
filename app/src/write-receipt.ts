import { ApiError } from "./api-error";

export const receiptTimers = {
  pollMs: 1500,
  windowMs: 30_000,
  sleep: (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms)),
  now: (): number => Date.now(),
};

export type ReceiptRead = (operationId: string) => Promise<any>;

type Verdict =
  | { state: "committed" | "not_applied"; receipt: any }
  | { state: "held" | "unknown" };

const OPERATION_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function receiptId(body: unknown): string | null {
  if (!body || typeof body !== "object") return null;
  const { operation_id, dry_run } = body as { operation_id?: unknown; dry_run?: unknown };
  if (dry_run === true) return null;
  return typeof operation_id === "string" && OPERATION_ID.test(operation_id) ? operation_id : null;
}

export function isWritePending(failure: unknown): boolean {
  const f = failure as { status?: unknown; code?: unknown } | null | undefined;
  return f?.status === 504 && f?.code === "graph_write_pending";
}

async function awaitReceipt(id: string, read: ReceiptRead): Promise<Verdict> {
  const t = receiptTimers;
  const deadline = t.now() + t.windowMs;
  for (;;) {
    let answer: any = null;
    try { answer = await read(id); } catch { answer = null; }
    const own = answer && typeof answer === "object" && answer.executed !== false
      && (answer.operation_id === undefined || answer.operation_id === id);
    const state = own ? answer.state : undefined;
    if (state === "committed" || state === "not_applied") return { state, receipt: answer };
    if (t.now() + t.pollMs > deadline)
      return { state: state === "pending" || state === "accepted" ? "held" : "unknown" };
    await t.sleep(t.pollMs);
  }
}

function recovered(id: string, receipt: any, executed: boolean): Record<string, unknown> {
  const summary = receipt?.result && typeof receipt.result === "object" ? receipt.result : {};
  return {
    ...summary, executed, operation_id: id, recovered: true,
    ...(executed ? { replayed: true } : { error: summary.error || "write_not_applied", rolled_back: true }),
  };
}

export const WRITE_MAY_HAVE_SAVED = "may have been saved, check before retrying";

function outcomeUnknown(id: string): ApiError {
  return new ApiError(WRITE_MAY_HAVE_SAVED, {
    status: 504, code: "write_outcome_unknown",
    body: { error: "write_outcome_unknown", applied: "unknown", operation_id: id },
  });
}

export async function settleReceipted(id: string, send: () => Promise<any>, read: ReceiptRead): Promise<any> {
  let resent = false;
  for (;;) {
    try { return await send(); }
    catch (failure) { if (!isWritePending(failure)) throw failure; }
    const verdict = await awaitReceipt(id, read);
    if (verdict.state === "committed") return recovered(id, verdict.receipt, true);
    if (verdict.state === "not_applied") return recovered(id, verdict.receipt, false);
    if (verdict.state === "held" || resent) throw outcomeUnknown(id);
    resent = true;
  }
}
