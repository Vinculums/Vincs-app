import { execSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { defineConfig, type Plugin } from "vite";
import { version } from "./package.json";

const buildSha = (() => {
  const fromCi = process.env.GITHUB_SHA;
  if (fromCi) return fromCi.slice(0, 7);
  try {
    return execSync("git rev-parse --short=7 HEAD", { encoding: "utf8" }).trim();
  } catch {
    return "";
  }
})();

const SIDECAR = process.env.VINC_SIDECAR || "http://127.0.0.1:8787";
const API_RE = new RegExp("^/(health|view|graph|recall|search|domains"
  + "|activate|backup|pin|ingest|jobs|share|coupling|brief"
  + "|suggest-ties|sync|connect|doc|docs|docs-in-range|node-context|edge-context"
  + "|ledger-drilldown|nav-tree|delete|delete-edge|promote-candidates"
  + "|topic-description|conversion|spaces"
  + "|conventions|types|templates|template"
  + "|changes"
  + "|roles|policies"
  + "|config|shutdown"
  + "|domain|evidence)(/|$|\\?)");

const WEB_BASE = "/app/";
const WEB_TOKENS = readFileSync(new URL("./src/tokens.web.css", import.meta.url), "utf8");
function background(selector: string): string {
  const at = WEB_TOKENS.indexOf(selector);
  const value = at < 0 ? null : /--background:\s*([^;]+);/.exec(WEB_TOKENS.slice(at, WEB_TOKENS.indexOf("}", at)));
  if (!value?.[1]) throw new Error(`src/tokens.web.css has no --background under ${selector}`);
  return "hsl(" + value[1].trim().split(/\s+/).join(", ") + ")";
}
const LIGHT = background(":root[data-skin=\"web\"] {");
const DARK = background(":root[data-skin=\"web\"][data-theme=\"dark\"] {");
const PREPAINT = "try{var l=localStorage,p=l.getItem('vinc.theme')||l.getItem('vinc.site.theme.v3')||'light';"
  + "var _t=p==='dark'||(p==='auto'&&matchMedia('(prefers-color-scheme: dark)').matches)?'dark':'light'"
  + "}catch(e){_t=\"light\"}"
  + "document.documentElement.dataset.theme=_t;var _m=document.createElement(\"meta\");_m.name=\"theme-color\";"
  + `_m.content=_t==="light"?"${LIGHT}":"${DARK}";document.head.appendChild(_m)`;
function webShell(): Plugin {
  let base = "/";
  return {
    name: "vinc-web-shell",
    configResolved(config) { base = config.base; },
    transformIndexHtml(html) {
      if (base !== WEB_BASE) return html;
      if (process.env.VITE_SELF_HOSTED === "1") {
        return html
          .replace("<html lang=\"en\">", "<html lang=\"en\" data-skin=\"web\">")
          .replace("</head>", `<script>${PREPAINT}</script>\n  </head>`);
      }
      return html
        .replace("<html lang=\"en\">", "<html lang=\"en\" data-skin=\"web\">")
        .replace("</head>", `<script>${PREPAINT}</script>`
          + "<link rel=\"preload\" href=\"/assets/gnb.js\" as=\"script\" />\n  </head>")
        .replace("<body>", "<body>\n    <header id=\"site-gnb\" aria-hidden=\"true\"></header>");
    },
  };
}

export default defineConfig({
  plugins: [webShell()],
  base: process.env.VITE_BASE || "/",
  define: {
    __APP_VERSION__: JSON.stringify(version),
    __BUILD_SHA__: JSON.stringify(buildSha),
  },
  server: {
    proxy: { [API_RE.source]: { target: SIDECAR, changeOrigin: true } },
  },
});
