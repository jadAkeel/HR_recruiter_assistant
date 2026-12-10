# Recruiter workspace frontend

React 19 and TypeScript application built with Vite and Tailwind CSS. It provides job management, CV upload, matching explanations, interview pages and reports.

## Development

Use Node.js 24. The lockfile was resolved with npm 11.21.3 to include optional WASI peer dependencies across platforms; use that npm version when regenerating it. From this directory:

```powershell
npm ci
npm run dev
```

The development server listens at `http://127.0.0.1:5187` and proxies `/api` to `http://127.0.0.1:8017`. Set `VITE_API_PROXY_TARGET` to change that backend target. The server refuses to take an occupied port.

## API configuration

| Variable | Purpose |
| --- | --- |
| `VITE_API_BASE_URL` | HTTP API origin or prefix; defaults to `/api/v1` |
| `VITE_WS_BASE_URL` | Optional direct backend URL for WebSockets when HTTP uses a hosting proxy |
| `VITE_API_PROXY_TARGET` | Local Vite proxy target; not a production proxy setting |

Vite embeds public variables during the build. Never put secrets in `VITE_*` values. Shared URL helpers normalize origins and avoid duplicating `/api/v1`. The Axios client attaches access tokens and shares one refresh request between concurrent authentication failures.

## Checks and deployment

```powershell
npm test
npm run lint
npm run build
```

`npm test` uses Node's built-in test runner for URL configuration regressions. Build output is `dist`; the build also copies `index.html` to `404.html` for static-host fallback. `vercel.json` handles SPA routing and the current HTTP backend proxy. WebSockets connect directly to the backend.

See [the deployment guide](../DEPLOYMENT.md) before changing hosts. Updating Vercel rewrites alone does not update WebSocket origins or backend CORS settings.
