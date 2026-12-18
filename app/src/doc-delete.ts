import { api, cfg, shellInvoke, ApiError, type Scope } from "./api";
import { parseEnvelope } from "./api-error";

type DeleteOutcome = "deleted" | "present" | "unknown";

async function logFailure(operation: string, failure: any): Promise<void> {
  const status = Number(failure?.status) || 0;
  const rawCode = failure instanceof ApiError ? failure.code : failure?.code || parseEnvelope(failure).code;
  const code = typeof rawCode === "string" && /^[a-z_][a-z0-9_]{0,63}$/i.test(rawCode)
    ? rawCode : status ? "http_error" : "network_or_operation_error";
  const message = `${operation} failed status=${status} code=${code}`;
  console.warn(`[doc-delete] ${message}`);
  const invoke = await shellInvoke();
  if (invoke) await invoke("plugin:log|log", { level: 4, message, location: "doc-delete" })
    .catch(() => undefined);
}

export async function checkDocumentDeletion(owner: string, id: string,
                                          scope: Scope): Promise<DeleteOutcome> {
  try {
    const doc = await api.docGet(owner, id, scope);
    if (doc.executed) return "present";
    if (doc.error === "unknown doc_id") return "deleted";
    await logFailure("doc/read after delete", doc);
  } catch (failure: any) {
    if (failure?.status === 404 && failure?.code === "not_found") return "deleted";
    await logFailure("doc/read after delete", failure);
  }
  return "unknown";
}

export async function deleteDocument(owner: string, id: string,
    scope: Scope = { team: cfg.team || null }): Promise<DeleteOutcome> {
  try {
    const guard = await api.previewDocDelete(owner, id, scope);
    const result = await api.docDelete(owner, id, scope, guard);
    if (result.executed) return "deleted";
    await logFailure("doc/delete", result);
  } catch (failure) {
    await logFailure("doc/delete", failure);
  }
  return checkDocumentDeletion(owner, id, scope);
}
