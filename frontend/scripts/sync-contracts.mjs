// Re-copies the backend's generated types and sample payload into the frontend.
import { copyFileSync, readFileSync, writeFileSync } from "node:fs";

const banner = "// Copied from ../contracts/api.ts by `npm run sync:contracts`. Do not edit by hand.\n\n";
const source = readFileSync("../contracts/api.ts", "utf8")
  .replaceAll("\r\n", "\n")
  .replace(/^\/\/ GENERATED.*\n+/, "");
writeFileSync("types/contracts.ts", banner + source);
copyFileSync("../contracts/mock_results.json", "lib/logpulse/samples/disk_full.json");
