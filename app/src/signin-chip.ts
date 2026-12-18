import { COPY } from "./copy";
import { IN_SHELL, remote } from "./api";
import { connectAccount, hasAccount } from "./account-connect";
import { esc, showNotice } from "./components";

let attempt: AbortController | null = null;
let mounted = false;

export function signInChipWanted(): boolean {
  return IN_SHELL && !remote() && !hasAccount();
}

function paint(): void {
  const slot = document.getElementById("tb-space");
  if (!slot) return;
  const held = slot.querySelector<HTMLButtonElement>("#tb-signin");
  if (!signInChipWanted()) {
    attempt?.abort();
    attempt = null;
    held?.remove();
    return;
  }
  if (held) return;
  const c = COPY.signInChip;
  slot.insertAdjacentHTML("afterbegin",
    `<button class="tb-signin" id="tb-signin" type="button" data-tip="${esc(c.tip)}">${esc(c.label)}</button>`);
  const btn = slot.querySelector<HTMLButtonElement>("#tb-signin")!;
  btn.addEventListener("click", () => void toggle(btn));
}

async function toggle(btn: HTMLButtonElement): Promise<void> {
  const c = COPY.signInChip;
  if (attempt) {
    attempt.abort();
    return;
  }
  const current = new AbortController();
  attempt = current;
  btn.dataset.busy = "";
  btn.textContent = c.busy;
  btn.setAttribute("aria-label", c.busyLabel);
  const r = await connectAccount(undefined, { signal: current.signal });
  if (attempt === current) attempt = null;
  delete btn.dataset.busy;
  btn.textContent = c.label;
  btn.removeAttribute("aria-label");
  if (r === "connected") {
    paint();
    const { offerAccountMove } = await import("./storage-mode");
    await offerAccountMove();
    return;
  }
  if (r === "aborted") return;
  await showNotice(r === "expired" ? c.expired : c.failed, c.ok);
}

export function mountSignInChip(): void {
  if (!mounted) {
    mounted = true;
    addEventListener("vinc:linked", paint);
    addEventListener("vinc:unlinked", paint);
  }
  paint();
}
