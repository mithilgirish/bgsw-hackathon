# How the Dashboard reaches the backend

The browser calls `/api/...` on the frontend server, which forwards to the backend (`next.config.ts`).
There is nothing to configure when the backend runs on `127.0.0.1:8000`.

| Setting | Result |
|---|---|
| nothing | live backend at `http://127.0.0.1:8000` |
| `BACKEND_URL=<url>` | live backend somewhere else (read at build time) |
| `NEXT_PUBLIC_API_URL=<url>` | the browser calls the backend directly; add this origin to `CORS_ORIGINS` |
| `NEXT_PUBLIC_USE_MOCKS=true` | bundled sample data, no backend needed |

Restart `npm run dev`, or rebuild, after changing any of these.

- All requests are in `api.ts`. No component calls `fetch` directly.
- Types are copied from `contracts/`. After a contract change run `npm run sync:contracts`,
  then `npm run typecheck`.
- `saved.ts` keeps analyses in the browser (IndexedDB, newest 30). A result the browser already holds is not
  downloaded again (the server answers 304), and with the backend off the last one for each selection is shown,
  labelled with when it was saved. Clearing the site's data in the browser removes them.

## Uploaded logs

The backend analyses only the dataset's applications, so uploads take a different path:

1. `POST /upload-api/uploads` (this server) checks the files and stores them in `data/uploads/`, laid out like
   a data folder.
2. This server starts a second copy of the unchanged backend with `LOGPULSE_DATA_DIR=data/uploads`
   (`scripts/upload_backend.py`, a free local port). It stops when the frontend server does.
3. Run, progress, results, chat and decisions for an `upload_...` application go to it through
   `/upload-api/api/...`. Ask `apiFor(application_id)` for the right client.

- Only Hadoop (log4j) container logs can be parsed. One upload is one application; at most 200 files and 50 MB.
- The dataset in `data/` is never touched, so uploads do not reach training or evaluation.
- An upload's result says `scenario_id: "normal"` because the contract has no other value. The page ignores it.
- The Advisor settings are the main backend's: `LLM_MODE=local_only` keeps log lines on the machine.
- Uploads and their analyses stay in `data/uploads/`. Stop the app and delete that folder to remove them.
- Needs `uv sync` beside the frontend. It does not work in the Docker setup, where the frontend has no Python.

## Model results on the Evaluation page

The backend's report carries only a summary of the trained models. `/model-card` (this server) reads the full
`model_card.json` from the models folder (`LOGPULSE_MODELS_DIR`, else `app/ml/models_holdout`) on each request. The
page shows it only when its figures match the report's, and says so when it cannot (as in the Docker setup). Set
`LOGPULSE_MODELS_DIR` in the environment, not only in `.env`, if you change it.
