import * as esbuild from "esbuild";
import { mkdirSync, copyFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// fileURLToPath, not .pathname: on Windows .pathname keeps a leading
// "/C:/..." that fs cannot use.
const outdir = fileURLToPath(new URL("../maestro/web_dist/", import.meta.url));
mkdirSync(outdir, { recursive: true });
await esbuild.build({
  entryPoints: ["src/main.jsx"],
  bundle: true,
  minify: true,
  sourcemap: false,
  format: "iife",
  target: ["es2020"],
  outfile: `${outdir}console.js`,
  logLevel: "warning",
});
copyFileSync("index.html", `${outdir}index.html`);
console.log("built maestro/web_dist/");
