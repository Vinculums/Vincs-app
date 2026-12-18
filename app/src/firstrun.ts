import { COPY } from "./copy";
import { hasAccount, connectAccount, openBrowser } from "./account-connect";
import { IN_SHELL, WEB, chooseThisDevice, dataMode, ensureSidecar, localStoreHasData, logError, storage } from "./api";
import { loaderInline } from "./vinc-loaders.js";
import { pushLayer } from "./keys";

export function needsSignIn(): boolean {
  const devShow = !IN_SHELL && !WEB && localStorage.getItem("vinc.dev.signin") === "1";
  return (IN_SHELL || devShow) && !hasAccount() && dataMode.get() !== "local";
}

export type FirstChoice = "signed-in" | "this-device";

export async function settleChosenMode(sidecar: Promise<unknown>, waitMs = 20_000): Promise<void> {
  if (!IN_SHELL || hasAccount() || dataMode.get() !== null) return;
  const conf = await Promise.race([
    sidecar.then(() => storage.config()).catch(() => null),
    new Promise<null>((r) => setTimeout(() => r(null), waitMs)),
  ]);
  if (conf?.mode_chosen && conf.mode === "local") dataMode.set("local");
}

let pending: Promise<FirstChoice> | null = null;

// ds-allow: Google 로고는 Google 브랜드 지침이 정한 네 색 그대로여야 한다(앱 팔레트가 아니다). 웹 로그인과 같은 도형이다.
const GOOGLE_G = `<svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>`;

function openSignInScreen(reason: "first" | "expired") {
  const c = reason === "expired" ? { ...COPY.firstRun, title: COPY.firstRun.titleExpired } : COPY.firstRun;
  const shell = document.getElementById("shell");
  const screen = document.createElement("section");
  screen.id = "signin-screen";
  screen.setAttribute("role", "dialog");
  screen.setAttribute("aria-modal", "true");
  screen.setAttribute("aria-labelledby", "signin-title");
  screen.innerHTML = `
    <div class="si-card">
      <span class="brand-logo si-mark" role="img" aria-label="Vinc"></span>
      <h1 class="si-title" id="signin-title">${c.title}</h1>
      <p class="si-lead">${reason === "expired" ? c.leadExpired : c.lead}</p>
      <button class="btn btn-primary si-cta" id="fr-signin" type="button">${c.signInCta}</button>
      <div class="si-or" aria-hidden="true"><span>${c.or}</span></div>
      <button class="btn si-google" id="fr-google" type="button">${GOOGLE_G}<span>${c.googleCta}</span></button>
      ${reason === "first" ? `<button class="btn si-cta si-local" id="fr-local" type="button">${c.localCta}</button>
      <p class="hint si-note si-local-hint">${c.localHint}</p>` : ""}
      <p class="si-state" id="fr-state" role="status" aria-live="polite"></p>
      <div class="si-progress" id="fr-progress" hidden aria-hidden="true">${loaderInline()}</div>
      <div class="si-actions" id="fr-actions" hidden>
        <button class="btn" id="fr-reopen" type="button" disabled>${c.reopen}</button>
        <button class="btn" id="fr-copy" type="button" disabled>${c.copyLink}</button>
        <button class="btn" id="fr-cancel" type="button">${c.cancel}</button>
      </div>
      <ul class="fr-why">${c.reasons.map((r) => `<li>${r}</li>`).join("")}</ul>
      <p class="hint si-note" id="fr-device">${c.localNote}</p>
      <p class="hint si-note">${c.agreeNote(
        `<a href="https://vincs.io/terms/" target="_blank" rel="noopener noreferrer">${c.terms}</a>`,
        `<a href="https://vincs.io/privacy/" target="_blank" rel="noopener noreferrer">${c.privacy}</a>`)}</p>
    </div>`;
  shell?.setAttribute("inert", "");
  document.body.append(screen);
  pushLayer({ alive: () => screen.isConnected });
  const btn = screen.querySelector<HTMLButtonElement>("#fr-signin")!;
  btn.focus();
  return {
    buttons: [btn, screen.querySelector<HTMLButtonElement>("#fr-google")!] as const,
    local: screen.querySelector<HTMLButtonElement>("#fr-local"),
    device: screen.querySelector<HTMLElement>("#fr-device")!,
    state: screen.querySelector<HTMLElement>("#fr-state")!,
    progress: screen.querySelector<HTMLElement>("#fr-progress")!,
    actions: screen.querySelector<HTMLElement>("#fr-actions")!,
    cancel: screen.querySelector<HTMLButtonElement>("#fr-cancel")!,
    reopen: screen.querySelector<HTMLButtonElement>("#fr-reopen")!,
    copy: screen.querySelector<HTMLButtonElement>("#fr-copy")!,
    legal: Array.from(screen.querySelectorAll<HTMLAnchorElement>(".si-note a")),
    close() { screen.remove(); shell?.removeAttribute("inert"); },
  };
}

export function requireSignIn(reason: "first" | "expired" = "first",
                              sidecar: Promise<unknown> = Promise.resolve()): Promise<FirstChoice> {
  if (pending) return pending;
  pending = new Promise<FirstChoice>((resolve) => {
    const c = COPY.firstRun;
    const { buttons, local, device, state, close, progress, actions, cancel, reopen, copy, legal } = openSignInScreen(reason);
    const [email, google] = buttons;
    let attempt: AbortController | null = null;
    let signInLink = "";
    let done = false;
    const busy = (value: boolean) => {
      buttons.forEach(b => { b.disabled = value; });
      if (local) local.disabled = value;
      progress.hidden = actions.hidden = !value;
    };
    const finish = (choice: FirstChoice) => {
      if (done) return;
      done = true;
      attempt?.abort(); attempt = null;
      pending = null;
      close();
      resolve(choice);
    };
    const sidecarUp = async (): Promise<boolean> => {
      const initialized = await sidecar.then(() => true, () => false);
      return initialized && await ensureSidecar().catch(() => false);
    };
    if (local) {
      void sidecar.then(() => storage.config()).then((conf) => {
        if (done || !conf?.mode_chosen || conf.mode !== "local") return;
        dataMode.set("local");
        finish("this-device");
      }).catch((e) => logError("firstrun.sidecar-config", e));
      void sidecar.then(() => localStoreHasData()).then((has) => {
        if (has && !done) device.textContent = c.deviceFound;
      }).catch((e) => logError("firstrun.local-store", e));
      local.addEventListener("click", async () => {
        if (attempt || done) return;
        busy(true);
        actions.hidden = true;
        state.textContent = c.localSaving;
        const ready = await sidecarUp();
        if (done) return;
        if (!ready) { busy(false); state.textContent = c.localDown; return; }
        if (await chooseThisDevice()) { finish("this-device"); return; }
        if (done) return;
        busy(false);
        state.textContent = c.localFailed;
      });
    }
    cancel.addEventListener("click", () => {
      attempt?.abort(); attempt = null; signInLink = "";
      busy(false); state.textContent = ""; email.focus();
    });
    reopen.addEventListener("click", () => {
      const current = attempt;
      if (signInLink) void openBrowser(signInLink).catch(() => {
        if (attempt === current) state.textContent = c.openFailed;
      });
    });
    copy.addEventListener("click", () => {
      const current = attempt, link = signInLink;
      if (link) void Promise.resolve().then(() => navigator.clipboard.writeText(link))
        .then(() => { if (attempt === current) state.textContent = c.copied; })
        .catch(() => { if (attempt === current) state.textContent = c.copyFailed; });
    });
    legal.forEach(a => a.addEventListener("click", event => {
      event.preventDefault();
      void openBrowser(a.href).catch(() => { state.textContent = c.openFailed; });
    }));
    const start = async (via?: "google") => {
      if (attempt) return;
      const current = new AbortController(); attempt = current;
      const active = () => attempt === current && !current.signal.aborted;
      signInLink = ""; reopen.disabled = copy.disabled = true;
      busy(true);
      state.textContent = c.opening;
      const initialized = await sidecar.then(() => true, () => false);
      if (!active()) return;
      const ready = initialized && await ensureSidecar().catch(() => false);
      if (!active()) return;
      if (!ready) {
        attempt = null; busy(false);
        state.textContent = c.localDown;
        return;
      }
      const r = await connectAccount(s => {
        if (active()) state.textContent = s === "waiting" ? c.waiting : c.opening;
      }, { via, signal: current.signal, onLink: url => {
        if (!active()) return;
        signInLink = url; reopen.disabled = copy.disabled = false;
      } });
      if (!active()) return;
      attempt = null; signInLink = ""; busy(false);
      if (r === "connected") {
        finish("signed-in");
        return;
      }
      if (r === "aborted") { state.textContent = ""; return; }
      state.textContent = r === "expired" ? c.expired : c.failed;
    };
    email.addEventListener("click", () => void start());
    google.addEventListener("click", () => void start("google"));
  });
  return pending!;
}
