/**
 * A second copy of the backend, reading only the upload folder. The main one analyses just the dataset's
 * applications, so this is how uploads reach the same agents and models. Started on first use. Server only.
 */
import "server-only";
import { spawn, type ChildProcess } from "node:child_process";
import { existsSync } from "node:fs";
import { createServer } from "node:net";
import path from "node:path";
import { missingTemplates, REPO, UploadError, WORKSPACE } from "./upload-store";

const SCRIPT = path.join(/* turbopackIgnore: true */ process.cwd(), "scripts", "upload_backend.py");
const VENV_PYTHON = path.join(
  REPO,
  ".venv",
  process.platform === "win32" ? "Scripts" : "bin",
  process.platform === "win32" ? "python.exe" : "python",
);
const START_TIMEOUT_MS = 120_000;

/** The interpreter that can import this repo. `python app.py` passes its own. */
function pythonBinary() {
  const home = process.env.HOME ?? "";
  const candidates = [
    process.env.LOGPULSE_PYTHON,
    VENV_PYTHON,
    path.join(home, "miniconda3", "envs", "ai_env", "bin", "python"),
    path.join(home, "anaconda3", "envs", "ai_env", "bin", "python"),
  ];
  return candidates.find((candidate) => candidate && existsSync(candidate)) ?? null;
}

/** Why uploads cannot be analysed here, or null. */
export function unavailable() {
  if (!existsSync(path.join(REPO, "app", "main.py")) || !pythonBinary()) {
    return "Uploads need the backend's Python. Start the site with `python app.py` from the project folder.";
  }
  return missingTemplates();
}

interface Engine {
  child: ChildProcess;
  url: Promise<string>;
}

// Kept on globalThis so a code reload in development does not start a second one.
const shared = globalThis as typeof globalThis & { logpulseEngine?: Engine };

const freePort = () =>
  new Promise<number>((resolve, reject) => {
    const server = createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      server.close(() => (address && typeof address === "object" ? resolve(address.port) : reject(new Error("No port"))));
    });
  });

async function ready(url: string, child: ChildProcess) {
  const deadline = Date.now() + START_TIMEOUT_MS;
  while (Date.now() < deadline && child.exitCode === null && child.signalCode === null) {
    try {
      if ((await fetch(`${url}/api/health`, { signal: AbortSignal.timeout(2_000) })).ok) return;
    } catch {
      // Still loading its models.
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  child.kill();
  throw new UploadError("The analysis engine for uploads did not start. The frontend server's log says why.", 503);
}

/** The engine's address, starting it if it is not running. */
export async function engine(): Promise<string> {
  const reason = unavailable();
  if (reason) throw new UploadError(reason, 503);
  const running = shared.logpulseEngine;
  if (running && running.child.exitCode === null && running.child.signalCode === null) return running.url;

  const port = await freePort();
  const python = pythonBinary();
  if (!python) throw new UploadError("Uploads need the backend's Python. Start the site with `python app.py`.", 503);
  // Another request may have started it while we waited for the port.
  if (shared.logpulseEngine !== running) return engine();
  const child = spawn(python, [SCRIPT, String(port)], {
    cwd: REPO,
    // This process reads only data/uploads. The main API keeps reading data/.
    env: { ...process.env, LOGPULSE_DATA_DIR: WORKSPACE, LOGPULSE_PYTHON: python, PYTHONPATH: REPO },
    stdio: ["pipe", "inherit", "inherit"],
  });
  const url = `http://127.0.0.1:${port}`;
  const started: Engine = { child, url: ready(url, child).then(() => url) };
  const forget = () => {
    if (shared.logpulseEngine === started) delete shared.logpulseEngine;
  };
  child.once("exit", forget);
  child.once("error", forget);
  started.url.catch(forget);
  shared.logpulseEngine = started;
  return started.url;
}
