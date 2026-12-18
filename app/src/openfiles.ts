import { IN_SHELL, logError, shellInvoke } from "./api";

type Opened = { name: string; b64: string };

function bytesOf(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function drain(): Promise<void> {
  const invoke = await shellInvoke();
  if (!invoke) return;
  let files: Opened[] = [];
  try {
    files = (await invoke("take_pending_files")) || [];
  } catch {
    return;
  }
  for (const f of files) {
    try {
      const { fromBytes } = await import("./packfile");
      const { openImportSheet } = await import("./sheets");
      openImportSheet(await fromBytes(bytesOf(f.b64)), undefined, f.name);
    } catch (e) {
      console.error(`[open] ${f.name} 을(를) 열지 못했다`, e);
    }
  }
}

export function wireFileAssociations(): void {
  if (!IN_SHELL) return;
  void drain();
  void (async () => {
    try {
      const { listen } = await import("@tauri-apps/api/event");
      await listen("vinc://open-files", () => void drain());
    } catch (e) {
      logError("openfiles.listen", e);
    }
  })();
}
