// Build the tablet client into dist/.
import { build } from "esbuild";
import { copyFileSync, mkdirSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(fileURLToPath(import.meta.url));
const dist = join(root, "dist");
rmSync(dist, { recursive: true, force: true });
mkdirSync(dist, { recursive: true });

await build({
  entryPoints: [join(root, "src/main.ts")],
  outfile: join(dist, "app.js"),
  bundle: true,
  minify: true,
  target: "safari15",
  format: "iife",
  logLevel: "warning",
});
for (const f of ["index.html", "styles.css"]) copyFileSync(join(root, f), join(dist, f));
console.log("Build OK: dist/");
