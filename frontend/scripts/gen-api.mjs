// Generates lib/api/schema.d.ts from the backend's OpenAPI document.
// Uses OPENAPI_URL (default http://localhost:8000/openapi.json) and falls back to the
// committed ../docs/openapi.json when the backend is not running.
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const out = "lib/api/schema.d.ts";
const url = process.env.OPENAPI_URL ?? "http://localhost:8000/openapi.json";
const committed = fileURLToPath(new URL("../../docs/openapi.json", import.meta.url));

async function reachable(target) {
  try {
    const response = await fetch(target, { signal: AbortSignal.timeout(3000) });
    return response.ok;
  } catch {
    return false;
  }
}

const source = (await reachable(url)) ? url : committed;
if (source === committed && !existsSync(committed)) {
  console.error("Backend not reachable and docs/openapi.json is missing.");
  process.exit(1);
}
console.log(`Generating ${out} from ${source}`);
execFileSync("npx", ["openapi-typescript", source, "-o", out], { cwd: root, stdio: "inherit" });
