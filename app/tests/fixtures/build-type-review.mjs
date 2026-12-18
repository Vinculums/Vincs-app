import { build } from "esbuild";
import { fileURLToPath } from "node:url";
const here = (p) => fileURLToPath(new URL(p, import.meta.url));
export async function bundle(outdir) {
  await build({
    entryPoints: [here("./type-review-entry.js")], bundle: true, outdir, format: "iife", logLevel: "error",
    loader: { ".svg": "dataurl", ".woff2": "dataurl", ".woff": "dataurl", ".ttf": "dataurl", ".png": "dataurl" },
    plugins: [{ name: "api-stub", setup(b) {
      b.onResolve({ filter: /^\.\/api$/ }, () => ({ path: here("./type-review-api.js") }));
      b.onResolve({ filter: /^\/[^/]/ }, (a) => a.kind === "url-token" ? { path: a.path, external: true } : undefined);
    } }],
  });
}
