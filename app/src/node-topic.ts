const DOMAIN_PREFIX = "domain:";

export const topicOf = (n: { id: string; kind?: string; domain?: string }): string =>
  n.kind === "domain" || n.id.startsWith(DOMAIN_PREFIX) ? n.id.slice(DOMAIN_PREFIX.length) : n.domain || "";
