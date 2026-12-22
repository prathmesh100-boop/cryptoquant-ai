// Copies the production build (dist/) into ../dashboard so your existing FastAPI
// backend serves it at http://127.0.0.1:8000. No backend code is modified.
import { cpSync, existsSync, mkdirSync, readdirSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const target = join(root, "..", "dashboard");
const legacy = join(root, "..", "dashboard_legacy");

if (!existsSync(dist)) { console.error("dist/ not found. Run `npm run build` first."); process.exit(1); }
if (existsSync(join(target, "index.html")) && !existsSync(legacy)) {
  cpSync(target, legacy, { recursive: true });
  console.log("Backed up old dashboard to dashboard_legacy/");
}
mkdirSync(target, { recursive: true });
for (const f of readdirSync(target)) rmSync(join(target, f), { recursive: true, force: true });
cpSync(dist, target, { recursive: true });
console.log("Deployed to", target, "-> open http://127.0.0.1:8000");
