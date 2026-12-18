import { palette, hexStr } from "./theme";

let katexP: Promise<typeof import("katex")> | null = null;
let mermaidP: Promise<typeof import("mermaid")> | null = null;

function katex() {
  if (!katexP) katexP = import("katex").then(async (m) => {
    await import("katex/dist/katex.min.css");
    return m;
  });
  return katexP;
}

const isDark = () => document.documentElement.dataset.theme === "dark";

function mermaidTheme() {
  if (!isDark()) return { theme: "neutral" as const };
  const p = palette.dark, c = hexStr;
  return { theme: "base" as const, themeVariables: {
    darkMode: true, background: c(p.background), fontFamily: "inherit",
    primaryColor: c(p.card), primaryTextColor: c(p.text), primaryBorderColor: c(p.textSoft),
    secondaryColor: c(p.surface), tertiaryColor: c(p.background),
    lineColor: c(p.textSoft), textColor: c(p.text), mainBkg: c(p.card), nodeBorder: c(p.textSoft),
    clusterBkg: c(p.surface), clusterBorder: c(p.line), edgeLabelBackground: c(p.surface),
    noteBkgColor: c(p.surface), noteTextColor: c(p.text), noteBorderColor: c(p.line),
  } };
}

function mermaid() {
  if (!mermaidP) mermaidP = import("mermaid").then((m) => {
    m.default.initialize({ startOnLoad: false, securityLevel: "strict", ...mermaidTheme() });
    return m;
  });
  return mermaidP;
}

export async function fillMath(el: HTMLElement, tex: string, display: boolean): Promise<void> {
  try {
    const k = await katex();
    k.default.render(tex, el, { displayMode: display, throwOnError: false });
  } catch {
    el.textContent = display ? `$$${tex}$$` : `$${tex}$`;
  }
}

let seq = 0;
export async function fillMermaid(el: HTMLElement, src: string): Promise<void> {
  try {
    const m = await mermaid();
    const { svg } = await m.default.render(`vinc-mmd-${++seq}`, src);
    el.innerHTML = svg;
  } catch (e) {
    const pre = document.createElement("pre");
    pre.textContent = src;
    el.replaceChildren(pre);
    void e;
  }
}

export function hydrateRich(root: ParentNode): void {
  root.querySelectorAll<HTMLElement>("[data-rich]").forEach((el) => {
    const kind = el.dataset.rich;
    const src = el.dataset.src || "";
    delete el.dataset.rich;
    if (kind === "math") void fillMath(el, src, true);
    else if (kind === "mermaid") void fillMermaid(el, src);
  });
}
