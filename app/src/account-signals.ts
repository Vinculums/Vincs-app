import { COPY } from "./copy";
import { esc } from "./components";

let notice: HTMLElement | null = null;

function showUnreachable(): void {
  if (notice) return;
  const c = COPY.accountMode;
  notice = document.createElement("div");
  notice.className = "error-banner acct-notice";
  notice.setAttribute("role", "alert");
  notice.innerHTML = `<span>${esc(c.unreachable)}</span>
    <button class="btn" type="button">${esc(c.retry)}</button>`;
  notice.querySelector("button")!.addEventListener("click", () => location.reload());
  document.body.appendChild(notice);
}

function hideUnreachable(): void {
  notice?.remove();
  notice = null;
}

export function mountAccountSignals(): void {
  addEventListener("vinc:account-unreachable", showUnreachable);
  addEventListener("vinc:account-reachable", hideUnreachable);
  addEventListener("vinc:team-key-required", () => {
    void import("./team-key").then(({ restoreTeamCredential }) => restoreTeamCredential());
  });
  addEventListener("vinc:signin-required", () => {
    void import("./firstrun")
      .then(({ requireSignIn }) => requireSignIn("expired"))
      .then(() => location.reload());
  });
}
