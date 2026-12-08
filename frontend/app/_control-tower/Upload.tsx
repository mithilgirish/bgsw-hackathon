"use client";

import { useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from "react";
import { MAX_BYTES, MAX_FILES, sendUpload, type Upload, type Uploads } from "@/lib/logpulse/uploads";
import { Icon, Sheet } from "./ui";

interface Picked {
  /** Path inside the picked folder, or just the file name. */
  path: string;
  file: File;
}

const size = (bytes: number) =>
  bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

const folderOf = (path: string) => path.slice(0, Math.max(path.lastIndexOf("/"), 0));

const hidden = (path: string) => path.split("/").some((part) => part.startsWith("."));

/** Every file under a dropped item, including those in folders. */
async function walk(entry: FileSystemEntry): Promise<Picked[]> {
  if (entry.isFile) {
    const file = await new Promise<File>((resolve, reject) => (entry as FileSystemFileEntry).file(resolve, reject));
    return [{ path: entry.fullPath.replace(/^\//, ""), file }];
  }
  const reader = (entry as FileSystemDirectoryEntry).createReader();
  const found: Picked[] = [];
  // A folder is listed in batches; an empty one ends it.
  for (;;) {
    const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
    if (!batch.length || found.length > MAX_FILES) return found;
    for (const child of batch) found.push(...(await walk(child)));
  }
}

export function UploadSheet({
  open,
  uploads,
  onClose,
  onUploaded,
  onSelect,
}: {
  open: boolean;
  uploads: Uploads | null;
  onClose: () => void;
  onUploaded: (upload: Upload) => void;
  onSelect: (id: string) => void;
}) {
  const [picked, setPicked] = useState<Picked[]>([]);
  const [name, setName] = useState("");
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);

  const total = picked.reduce((sum, p) => sum + p.file.size, 0);
  const folders = new Set(picked.map((p) => folderOf(p.path))).size;
  const tooMuch =
    picked.length > MAX_FILES
      ? `That is more than ${MAX_FILES} files.`
      : total > MAX_BYTES
        ? `That is more than ${size(MAX_BYTES)}.`
        : null;
  const suggested =
    (picked.length && folderOf(picked[0].path).split("/").at(-1)) ||
    (picked.length === 1 ? picked[0].file.name : picked.length ? `${picked.length} log files` : "");

  const add = (files: Picked[]) => {
    setError(null);
    setPicked((current) => {
      const next = new Map(current.map((p) => [p.path, p]));
      for (const item of files) if (!hidden(item.path)) next.set(item.path, item);
      return [...next.values()];
    });
  };

  const choose = (event: ChangeEvent<HTMLInputElement>) => {
    add(Array.from(event.target.files ?? [], (file) => ({ path: file.webkitRelativePath || file.name, file })));
    event.target.value = ""; // so choosing the same file again still counts
  };

  const drop = (event: DragEvent) => {
    event.preventDefault();
    setOver(false);
    if (busy) return;
    // Entries must be read now: the browser empties the transfer once this handler returns.
    const entries = Array.from(event.dataTransfer.items, (item) => item.webkitGetAsEntry()).filter((e) => e !== null);
    // Some drag sources give plain files without entries.
    if (!entries.length) return add(Array.from(event.dataTransfer.files, (file) => ({ path: file.name, file })));
    Promise.all(entries.map(walk)).then(
      (found) => add(found.flat()),
      () => setError("Those files could not be read."),
    );
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!picked.length || tooMuch || busy) return;
    const controller = (request.current = new AbortController());
    setBusy(true);
    setError(null);
    try {
      const upload = await sendUpload(picked.map((p) => p.file), name.trim() || suggested, controller.signal);
      if (controller.signal.aborted) return;
      setPicked([]);
      setName("");
      onUploaded(upload);
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "The upload failed.");
    } finally {
      if (request.current === controller) setBusy(false);
    }
  };

  // Closing the sheet during an upload cancels it, so it cannot replace what is on screen later.
  const close = () => {
    request.current?.abort();
    setBusy(false);
    onClose();
  };

  return (
    <Sheet open={open} title="Upload logs" onClose={close}>
      <form className="ct-upload" onSubmit={submit}>
        <p className="ct-muted">
          Hadoop container logs from one application, with lines like{" "}
          <code>2015-10-18 18:01:47,978 INFO [main] org.apache.Class: message</code>. Keep the container file names: the
          models use them to find the job&apos;s master.
        </p>

        {uploads && !uploads.available && <p className="ct-inline-error" role="alert">{uploads.reason}</p>}

        <div
          className="ct-drop"
          data-over={over || undefined}
          onDragOver={(event) => {
            event.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={drop}
        >
          <p>Drop log files or a folder here</p>
          <div className="ct-drop-actions">
            <button type="button" className="ct-button-quiet" disabled={busy} onClick={() => fileInput.current?.click()}>
              Choose files
            </button>
            <button type="button" className="ct-button-quiet" disabled={busy} onClick={() => folderInput.current?.click()}>
              Choose a folder
            </button>
          </div>
          <input ref={fileInput} type="file" multiple hidden onChange={choose} />
          <input
            ref={(node) => {
              folderInput.current = node;
              node?.setAttribute("webkitdirectory", ""); // React's types do not know the attribute
            }}
            type="file"
            hidden
            onChange={choose}
          />
        </div>

        {picked.length > 0 && (
          <>
            <p className="ct-muted" role="status">
              {picked.length} {picked.length === 1 ? "file" : "files"} · {size(total)}{" "}
              <button type="button" className="ct-link" disabled={busy} onClick={() => setPicked([])}>
                Clear
              </button>
            </p>
            <ul className="ct-files">
              {picked.slice(0, MAX_FILES).map((item) => (
                <li key={item.path}>
                  <span>{item.path}</span>
                  <button
                    type="button"
                    className="ct-icon-button"
                    disabled={busy}
                    aria-label={`Remove ${item.path}`}
                    onClick={() => setPicked((current) => current.filter((p) => p.path !== item.path))}
                  >
                    <Icon name="close" size={14} />
                  </button>
                </li>
              ))}
            </ul>
            {folders > 1 && (
              <p className="ct-muted">
                These come from {folders} folders. One analysis treats them all as one application.
              </p>
            )}
            <label className="ct-field">
              Name
              <input value={name} placeholder={suggested} maxLength={80} onChange={(e) => setName(e.target.value)} />
            </label>
          </>
        )}

        {(tooMuch || error) && <p className="ct-inline-error" role="alert">{tooMuch ?? error}</p>}

        <button
          type="submit"
          className="ct-button"
          disabled={busy || !picked.length || tooMuch !== null || uploads?.available === false}
        >
          <Icon name="upload" />
          {busy ? "Uploading…" : "Upload and analyse"}
        </button>
        {busy && (
          <p className="ct-muted" role="status">
            The first upload also starts the analysis engine, which can take half a minute.
          </p>
        )}
        <p className="ct-muted">
          Files are stored on this machine. If a cloud language model is configured, the Advisor sends it log excerpts;
          set <code>LLM_MODE=local_only</code> to prevent that.
        </p>
      </form>

      {uploads && uploads.uploads.length > 0 && (
        <>
          <h3>Earlier uploads</h3>
          <ul className="ct-uploads">
            {uploads.uploads.map((upload) => (
              <li key={upload.id}>
                <span>
                  {upload.name}
                  <span className="ct-sub">
                    {upload.files} {upload.files === 1 ? "file" : "files"} · {upload.events.toLocaleString("en")} log
                    events · {new Date(upload.createdAt).toLocaleDateString([], { dateStyle: "medium" })}
                  </span>
                </span>
                <button type="button" className="ct-button-quiet" disabled={busy} onClick={() => onSelect(upload.id)}>
                  Open
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </Sheet>
  );
}
