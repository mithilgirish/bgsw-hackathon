/**
 * The measured results that ship with the served models, read from their folder on every request.
 * The backend's report carries only a summary of them. Needs the project folder beside the frontend.
 */
import { readFile } from "node:fs/promises";
import path from "node:path";
import { connection } from "next/server";

export async function GET() {
  await connection();
  const repo = path.resolve(/* turbopackIgnore: true */ process.cwd(), "..");
  const file = path.resolve(repo, process.env.LOGPULSE_MODELS_DIR || "app/ml/models_holdout", "model_card.json");
  try {
    return Response.json(JSON.parse(await readFile(file, "utf8")), { headers: { "Cache-Control": "no-store" } });
  } catch {
    return Response.json({ detail: "The model card is not available to this server." }, { status: 404 });
  }
}
