/**
 * Keeps uploaded logs on disk, laid out as a data folder the backend already understands:
 *
 *   data/uploads/raw/Hadoop/<upload id>/<container>.log
 *   data/uploads/hadoop_loghub/hadoop_test_normal    the list of what exists (not a claim that it is normal)
 *
 * It is separate from the dataset in data/, so uploads never reach training or evaluation. Server only.
 */
import "server-only";
import { createHash, randomUUID } from "node:crypto";
import { existsSync } from "node:fs";
import { copyFile, mkdir, readdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { MAX_BYTES, MAX_FILES, type Upload } from "./uploads";

/** The frontend server runs in frontend/, with the backend beside it. */
export const REPO = path.resolve(/* turbopackIgnore: true */ process.cwd(), "..");
export const WORKSPACE = path.join(REPO, "data", "uploads");
const DATASET = path.resolve(REPO, process.env.LOGPULSE_DATA_DIR || "data");
const TEMPLATES = path.join(DATASET, "hadoop_loghub", "Hadoop_templates.csv");

const RAW = path.join(WORKSPACE, "raw", "Hadoop");
const SPLITS = path.join(WORKSPACE, "hadoop_loghub");
const MANIFESTS = path.join(WORKSPACE, "manifests");

/** The same shape as the backend's parser (app/utils/parsers.py). */
const LOG_LINE = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}\s+(TRACE|DEBUG|INFO|WARN|ERROR|FATAL)\s+\[.*?\]\s+[\w.$-]+:/;

/** A message meant for the person uploading. */
export class UploadError extends Error {
  constructor(message: string, readonly status = 400) {
    super(message);
  }
}

export const missingTemplates = () =>
  existsSync(TEMPLATES) ? null : "The event templates are missing. Run `uv run python -m scripts.setup_data` first.";

/** A file name that is safe on disk. Container names are kept: the models read `_000001` as the job's master. */
function containerName(file: string, taken: Set<string>) {
  const base = path.basename(file.replaceAll("\\", "/")).replace(/\.(log|txt)$/i, "");
  const safe = base.replace(/[^\w.-]+/g, "_").replace(/^\.+/, "").slice(0, 100) || "log";
  let name = safe;
  for (let n = 2; taken.has(name.toLowerCase()); n += 1) name = `${safe}-${n}`;
  taken.add(name.toLowerCase());
  return name;
}

const countEvents = (text: string) => text.split("\n").reduce((n, line) => n + (LOG_LINE.test(line) ? 1 : 0), 0);

export async function listStored(): Promise<Upload[]> {
  const names = await readdir(MANIFESTS).catch(() => []);
  const entries = await Promise.all(
    names.filter((n) => n.endsWith(".json")).map(async (n) => {
      try {
        return JSON.parse(await readFile(path.join(MANIFESTS, n), "utf8")) as Upload;
      } catch {
        return null;
      }
    }),
  );
  return entries.filter((e) => e !== null).sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

async function writeWhole(file: string, content: string) {
  const temporary = `${file}.${randomUUID()}.tmp`;
  await writeFile(temporary, content);
  await rename(temporary, file);
}

/** Rebuild the list the backend reads from what is on disk. */
async function writeIndex() {
  const rows: string[] = [];
  for (const { id } of await listStored()) {
    for (const file of await readdir(path.join(RAW, id)).catch(() => [])) {
      rows.push(`${id}/${file.replace(/\.log$/, "")},1`);
    }
  }
  await writeWhole(path.join(SPLITS, "hadoop_test_normal"), `${rows.join("\n")}\n`);
}

let queue: Promise<unknown> = Promise.resolve();

/** One save at a time, so two uploads cannot overwrite each other's index. */
export function store(files: File[], name: string): Promise<Upload> {
  const result = queue.then(() => save(files, name));
  queue = result.catch(() => {});
  return result;
}

async function save(files: File[], name: string): Promise<Upload> {
  if (!files.length) throw new UploadError("Choose at least one log file.");
  if (files.length > MAX_FILES) throw new UploadError(`Upload at most ${MAX_FILES} files at once.`);
  if (files.reduce((sum, f) => sum + f.size, 0) > MAX_BYTES) {
    throw new UploadError(`The files are larger than ${MAX_BYTES / 1024 / 1024} MB together.`, 413);
  }

  const taken = new Set<string>();
  const kept: { container: string; content: Buffer; events: number }[] = [];
  const skipped: string[] = [];
  // Sorted, so the same files give the same upload however they were picked.
  for (const file of [...files].sort((a, b) => a.name.localeCompare(b.name))) {
    const content = Buffer.from(await file.arrayBuffer());
    const events = countEvents(content.toString("utf8"));
    if (events) kept.push({ container: containerName(file.name, taken), content, events });
    else skipped.push(file.name.slice(0, 200));
  }
  if (!kept.length) {
    throw new UploadError(
      "No Hadoop log lines found. Expected lines like `2015-10-18 18:01:47,978 INFO [main] org.apache.Class: message`.",
    );
  }

  const hash = createHash("sha256");
  for (const { container, content } of kept) hash.update(`${container}\0${content.length}\0`).update(content);
  const id = `upload_${hash.digest("hex").slice(0, 16)}`;

  await Promise.all([RAW, SPLITS, MANIFESTS].map((dir) => mkdir(dir, { recursive: true })));
  await copyFile(TEMPLATES, path.join(SPLITS, "Hadoop_templates.csv"));

  const folder = path.join(RAW, id);
  if (!existsSync(folder)) {
    const partial = path.join(RAW, `.${id}-${randomUUID()}`);
    try {
      await mkdir(partial);
      for (const { container, content } of kept) await writeFile(path.join(partial, `${container}.log`), content);
      await rename(partial, folder);
    } finally {
      await rm(partial, { recursive: true, force: true });
    }
  }

  const upload: Upload = {
    id,
    name: name.trim().slice(0, 80) || (kept.length === 1 ? kept[0].container : `${kept.length} log files`),
    createdAt: new Date().toISOString(),
    files: kept.length,
    events: kept.reduce((sum, f) => sum + f.events, 0),
    bytes: kept.reduce((sum, f) => sum + f.content.length, 0),
    skipped,
  };
  await writeWhole(path.join(MANIFESTS, `${id}.json`), JSON.stringify(upload));
  await writeIndex();
  return upload;
}
