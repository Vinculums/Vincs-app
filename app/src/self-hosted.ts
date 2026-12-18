export const SELF_HOSTED_BUILD: boolean = import.meta.env.VITE_SELF_HOSTED === "1";

let answeredByHub = false;

export function selfHosted(): boolean {
  return SELF_HOSTED_BUILD || answeredByHub;
}

export function noteMe(body: unknown): void {
  if (body && typeof body === "object" && (body as { self_hosted?: unknown }).self_hosted === true) {
    answeredByHub = true;
  }
}

export function mcpUrl(): string {
  return selfHosted() ? `${location.origin}/mcp` : "https://mcp.vincs.io/mcp";
}
