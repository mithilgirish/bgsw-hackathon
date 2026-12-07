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
