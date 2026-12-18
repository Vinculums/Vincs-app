import { COPY } from "./copy";
import { loaderInline } from "./vinc-loaders.js";

const IN_SHELL =
  location.protocol === "tauri:" || location.hostname === "tauri.localhost";

type Relaunch = () => Promise<void>;

export async function checkForUpdate(): Promise<void> {
  if (!IN_SHELL) return;

  let updater: typeof import("@tauri-apps/plugin-updater");
  let process: typeof import("@tauri-apps/plugin-process");
  try {
    updater = await import("@tauri-apps/plugin-updater");
    process = await import("@tauri-apps/plugin-process");
  } catch {
    return;
  }

  let update: Awaited<ReturnType<typeof updater.check>>;
  try {
    update = await updater.check();
  } catch {
    return;
  }
  if (!update) return;

  showToast(update, process.relaunch);
}

function showToast(
  update: { version: string; downloadAndInstall: (cb?: (e: DownloadEvent) => void) => Promise<void> },
  relaunch: Relaunch,
): void {
  const t = COPY.ui.update;
  const el = document.createElement("div");
  el.className = "update-toast";
  el.setAttribute("role", "status");
  el.innerHTML = `
    <span class="update-msg">${t.available(update.version)}</span>
    <span class="update-actions">
      <button class="btn" data-act="later">${t.later}</button>
      <button class="btn btn-primary" data-act="install">${t.install}</button>
    </span>`;
  document.body.appendChild(el);

  const msg = el.querySelector<HTMLElement>(".update-msg")!;
  const actions = el.querySelector<HTMLElement>(".update-actions")!;
  const dismiss = () => {
    if (!el.animate || window.matchMedia("(prefers-reduced-motion: reduce)").matches) { el.remove(); return; }
    const a = el.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 140, easing: "ease-out", fill: "forwards" });
    void a.finished.then(() => el.remove()).catch(() => el.remove());
  };

  el.querySelector<HTMLButtonElement>('[data-act="later"]')!
    .addEventListener("click", dismiss);

  el.querySelector<HTMLButtonElement>('[data-act="install"]')!
    .addEventListener("click", async () => {
      actions.remove();
      msg.innerHTML = loaderInline(t.downloading);
      try {
        let total = 0;
        let got = 0;
        await update.downloadAndInstall((e) => {
          if (e.event === "Started") {
            total = e.data.contentLength ?? 0;
          } else if (e.event === "Progress") {
            got += e.data.chunkLength;
            msg.innerHTML = loaderInline(total > 0
              ? t.pct(Math.min(100, Math.round((got / total) * 100)))
              : t.downloading);
          } else if (e.event === "Finished") {
            msg.innerHTML = loaderInline(t.installing);
          }
        });
        await relaunch();
      } catch {
        msg.textContent = t.failed;
        setTimeout(dismiss, 6000);
      }
    });
}

type DownloadEvent =
  | { event: "Started"; data: { contentLength?: number } }
  | { event: "Progress"; data: { chunkLength: number } }
  | { event: "Finished"; data?: unknown };
