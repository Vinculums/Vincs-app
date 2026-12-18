
export const KEYWORDS = ["trace", "ids", "doc", "read", "as"] as const;

export type ViewSelection =
  | { kind: "all" }
  | { kind: "domains"; domains: string[] }
  | { kind: "node"; id: string; domains?: string[] }
  | { kind: "ids"; ids: string[] }
  | { kind: "doc"; id: string; domains?: string[] }
  | { kind: "read"; id: string; doc?: string; domains?: string[] };

const DEPTH_RE = /^d([0-9]{1,2})$/;

const enc = encodeURIComponent;

const isKeyword = (word: string) => (KEYWORDS as readonly string[]).includes(word);

const scopeSegment = (domains?: string[]): string => {
  const scope = (domains || []).filter(Boolean);
  if (!scope.length || scope.some(isKeyword)) return "";
  return scope.map(enc).join(",") + "/";
};

const readOf = (id: string, doc?: string, domains?: string[]): ViewSelection => ({
  kind: "read", id, ...(doc ? { doc } : {}), ...(domains ? { domains } : {}),
});

const fitsBoundary = (key: string, after: number): boolean =>
  key === "read" ? after === 1 || after === 2
    : (key === "trace" || key === "doc") && after === 1;

function scopedTarget(body: string[]): ViewSelection | null {
  for (let at = 1; at < body.length; at++) {
    const key = body[at]!;
    const rest = body.slice(at + 1);
    if (!fitsBoundary(key, rest.length) || !rest.every(Boolean)) continue;
    const domains = body.slice(0, at).join("/").split(",").filter(Boolean);
    if (!domains.length) continue;
    if (key === "trace") return { kind: "node", id: rest[0]!, domains };
    if (key === "doc") return { kind: "doc", id: rest[0]!, domains };
    return readOf(rest[0]!, rest[1], domains);
  }
  return null;
}

export function formatViewUrl(
  sel: ViewSelection,
  opts: { depth?: number; viewpoint?: string } = {},
): string {
  let base = "#view";
  if (sel.kind === "domains" && sel.domains.length)
    base += "/" + sel.domains.map(enc).join(",");
  else if (sel.kind === "node") base += `/${scopeSegment(sel.domains)}trace/${enc(sel.id)}`;
  else if (sel.kind === "ids" && sel.ids.length)
    base += "/ids/" + sel.ids.map(enc).join(",");
  else if (sel.kind === "doc") base += `/${scopeSegment(sel.domains)}doc/${enc(sel.id)}`;
  else if (sel.kind === "read")
    base += `/${scopeSegment(sel.domains)}read/${enc(sel.id)}` + (sel.doc ? `/${enc(sel.doc)}` : "");
  if (opts.depth && opts.depth > 0) base += `/d${opts.depth}`;
  if (opts.viewpoint && opts.viewpoint !== "3d") base += `/as/${enc(opts.viewpoint)}`;
  return base;
}

export function parseViewUrl(
  url: string,
): { sel: ViewSelection; depth: number; viewpoint: string } {
  const none = { sel: { kind: "all" } as ViewSelection, depth: 0, viewpoint: "" };
  if (!url || url.indexOf("#") < 0) return none;
  const parts = url.slice(url.indexOf("#")).split("/").map(decodeURIComponent);
  if (parts[0] !== "#view") return none;
  let body = parts.slice(1);
  let viewpoint = "";
  const asAt = body.indexOf("as");
  if (asAt >= 0) {
    viewpoint = body[asAt + 1] || "";
    body = body.slice(0, asAt);
  }
  let depth = 0;
  const tail = body[body.length - 1];
  const m = tail ? DEPTH_RE.exec(tail) : null;
  if (m) { depth = Number(m[1]); body = body.slice(0, -1); }
  if (!body.length) return { sel: { kind: "all" }, depth, viewpoint };
  const head = body[0]!;
  if (head === "trace")
    return body[1]
      ? { sel: { kind: "node", id: body[1] }, depth, viewpoint }
      : { ...none, depth, viewpoint };
  if (head === "ids") {
    const ids = (body[1] || "").split(",").filter(Boolean);
    return ids.length
      ? { sel: { kind: "ids", ids }, depth, viewpoint }
      : { ...none, depth, viewpoint };
  }
  if (head === "doc")
    return body[1]
      ? { sel: { kind: "doc", id: body[1] }, depth, viewpoint }
      : { ...none, depth, viewpoint };
  if (head === "read")
    return body[1]
      ? { sel: readOf(body[1], body[2]), depth, viewpoint }
      : { ...none, depth, viewpoint };
  const scoped = scopedTarget(body);
  if (scoped) return { sel: scoped, depth, viewpoint };
  const domains = body.join("/").split(",").filter(Boolean);
  return domains.length
    ? { sel: { kind: "domains", domains }, depth, viewpoint }
    : { ...none, depth, viewpoint };
}

export function viewAddress(
  base: string, space: string, sel: ViewSelection,
  opts: { depth?: number; viewpoint?: string } = {},
): string {
  return base + "?space=" + enc(space) + formatViewUrl(sel, opts);
}

const withoutScope = (sel: ViewSelection): ViewSelection => {
  if (sel.kind === "node") return { kind: "node", id: sel.id };
  if (sel.kind === "doc") return { kind: "doc", id: sel.id };
  if (sel.kind === "read") return readOf(sel.id, sel.doc);
  return sel;
};

export function absoluteViewUrl(
  sel: ViewSelection, opts: { depth?: number; viewpoint?: string }, space: string,
): string {
  return viewAddress(location.origin + location.pathname, space, withoutScope(sel), opts);
}
