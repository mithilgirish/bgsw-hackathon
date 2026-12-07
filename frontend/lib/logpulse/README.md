# Connecting the Control Tower to the backend

Create `frontend/.env.local`:

```
NEXT_PUBLIC_API_URL=http://localhost:8000
```

Restart `npm run dev` (these values are fixed at build time). The badge in the top bar
changes from "Sample data" to "Live backend".

| Setting | Result |
|---|---|
| no `NEXT_PUBLIC_API_URL` | bundled sample data |
| `NEXT_PUBLIC_API_URL` set | live backend |
| `NEXT_PUBLIC_USE_MOCKS=true` | sample data, even with a URL |
| `NEXT_PUBLIC_USE_MOCKS=false` and no URL | live, same origin (`/api/...` behind a reverse proxy) |

The backend must allow the frontend's origin in CORS (`localhost:3000` is allowed by default).

- All requests are in `api.ts`. No component calls `fetch` directly.
- Types are copied from `contracts/api.ts`. After a contract change run
  `npm run sync:contracts`, then `npm run typecheck`.
