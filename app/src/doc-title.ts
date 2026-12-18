import { COPY } from "./copy";

export const docTitle = (title?: string | null): string =>
  (title || "").trim() || COPY.ui.viewx.edTitlePlaceholder;

const FENCE = /^ {0,3}(`{3,}|~{3,})/;
const H1 = /^ {0,3}#(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$/;
const COMMENT = /^ {0,3}<!--/;

export function splitTitle(text: string): { title: string; body: string; line: number } {
  const lines = text.split("\n");
  let i = 0;
  if (lines[0]?.trim() === "---") {
    const end = lines.findIndex((l, k) => k > 0 && (l.trim() === "---" || l.trim() === "..."));
    if (end > 0) i = end + 1;
  }
  let fence = "";
  let comment = false;
  for (; i < lines.length; i++) {
    const l = lines[i].replace(/\r$/, "");
    if (comment) { comment = !l.includes("-->"); continue; }
    const f = FENCE.exec(l);
    if (fence) { if (f && f[1][0] === fence[0] && f[1].length >= fence.length) fence = ""; continue; }
    if (f) { fence = f[1]; continue; }
    if (COMMENT.test(l)) { comment = !l.includes("-->", l.indexOf("<!--") + 4); continue; }
    const m = H1.exec(l);
    if (!m) continue;
    const title = (m[1] || "").replace(/<!--.*?-->/g, "").trim().replace(/^#+$/, "").trim();
    return { title, body: [...lines.slice(0, i), ...lines.slice(i + 1)].join("\n"), line: i };
  }
  return { title: "", body: text, line: -1 };
}

export const bodyTitle = (text: string): string => splitTitle(text).title;

export function retitle(text: string, title: string): string {
  const { line } = splitTitle(text);
  if (line < 0) return text;
  const lines = text.split("\n");
  lines[line] = newDocText(title) + (lines[line].endsWith("\r") ? "\r" : "");
  return lines.join("\n");
}

export const newDocText = (title = ""): string => `# ${title.trim()}`;
