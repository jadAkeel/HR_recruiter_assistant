# Deployment guide

The current portfolio frontend is on Vercel and the API is on Render. `render.yaml` describes an alternative complete Render stack; applying it creates resources and does not update an unrelated manually configured service.

## Existing demo

| Component | Public URL |
| --- | --- |
| Frontend | https://ai-recruiter-assistant-tau.vercel.app |
| API liveness | https://ai-recuriter-yoy5.onrender.com/api/v1/health |
| Dependency readiness | https://ai-recuriter-yoy5.onrender.com/api/v1/ready |

On 10 December 2026, the active free database was `ai-recruiter-upwork-demo`, expiring on 15 December 2026 at 14:27 UTC. Database, Redis and real MiniLM embeddings reported ready. The deployed `rule` LLM provider reported degraded in production. Health alone does not establish a working interview, valid provider credentials or model quality.

## Availability and cost

[Render's Free documentation](https://render.com/docs/free) states that a free web service sleeps after 15 minutes without inbound traffic. Waking it can take about a minute. Free PostgreSQL expires 30 days after creation, and local files are ephemeral. Multiple accounts do not remove these per-service constraints.

The selected setup is Render only, using free services with cold starts accepted. Neon and other external database providers are outside the chosen setup. An immediately available demo would require a different hosting decision; no paid upgrade is authorized. Select the instance size from measured model memory, not just the minimum price. A single MiniLM model and one CV worker are the starting point; loading multilingual or speech models increases memory. Review current [Render pricing](https://render.com/pricing) before provisioning or upgrading.

The health-ping workflow is manual only. With `KEEP_ALIVE_ENABLED=true`, the backend pings itself from Sunday to Thursday, 07:00 to 18:00 Riyadh time (`KEEP_ALIVE_*` settings), and sleeps otherwise. A sleeping service cannot wake itself, so cron jobs in `frontend/vercel.json` call `frontend/api/wake.js` on the same days, starting between 07:00 and 08:00. This uses about 240 of the 750 free hours that Render shares between all free services in a workspace. Detecting a Render hostname alone does not enable it. Background pings do not provide an uptime guarantee and can consume the shared free-hour budget.

Free Render PostgreSQL does not renew. Before the current database expires, a replacement database must be prepared and connected if the demo is to keep working, even when its test data is disposable. Replacement or deletion of the current database has not been performed.

Before moving between accounts, inventory the service, database expiry, Redis, environment-variable names, deployed commit, CORS origins and public URLs. Back up existing data and keep credentials out of source control. Test the replacement before switching the frontend. Do not delete the old deployment until the cutover is verified.

## Backend settings

Set these on the API service. Never put backend secrets in the frontend.

| Setting | Required value or decision |
| --- | --- |
| `ENVIRONMENT` | `production` |
| `DATABASE_URL` | PostgreSQL connection URL for the intended database |
| `PGSSLMODE` | TLS mode required by the database provider, usually `require` |
| `REDIS_URL` | Redis/Render Key Value connection URL |
| `JWT_SECRET_KEY` | Unique random secret of at least 32 characters |
| `CORS_ORIGINS_STR` | Exact frontend origins, separated by commas |
| `TRUSTED_HOSTS_STR` | Explicit hostnames; Render's external hostname is appended automatically |
| `APP_BASE_URL` | Frontend URL used for interview invitation links |
| `EMBEDDING_PROVIDER` | `sentence-transformers` or a verified Ollama embedding service |
| `LLM_PROVIDER` | `openai` or a reachable `ollama` service for full readiness |
| `OPENAI_API_KEY` | Required when using OpenAI; needs a valid funded account |
| `AUTO_DETECT_LANG` | Disable on a constrained host if a second model cannot fit |
| `RUN_CV_WORKER_IN_API` | `true` for a single-service demo; `false` with a dedicated worker |
| `CV_WORKER_CONCURRENCY` | Start at `1` on a small instance |

OpenAI readiness checks configuration, not a billable model request. Verify an actual model operation separately. Do not switch production to hash embeddings to hide an unavailable model.

Use the Docker image to install CPU PyTorch wheels, production dependencies and the data catalog together. For a native Python deployment, install CPU PyTorch before `requirements-prod.txt` if appropriate for the target host, and prefetch embedding weights with `python scripts/download_models.py --skip-whisper --no-load-check`.

Run `alembic upgrade head` before starting Gunicorn/Uvicorn. Migration `0009_cv_queue_integrity` adds the upload table and candidate deduplication key. Do not start a new worker against an old schema.

## Frontend on Vercel

Deploy root `frontend` with Node.js 24, build command `npm ci && npm run build`, output `dist`.

```text
VITE_API_BASE_URL=/api/v1
VITE_WS_BASE_URL=https://ai-recuriter-yoy5.onrender.com/api/v1
```

`frontend/vercel.json` forwards HTTP API requests to the current Render backend and rewrites SPA deep links to the application. WebSockets go directly to Render. When changing the backend, update the rewrite and `VITE_WS_BASE_URL` together. Allow the frontend's exact origin in backend CORS and use it for `APP_BASE_URL`.

Vite variables are read at build time: redeploy after changing them. Preview deployments also need an explicitly allowed origin if they call the shared backend. Check the Vercel Git connection rather than assuming a Git push triggers a deployment.

## Complete Render blueprint

Review `render.yaml` before applying it. It defines an API, static frontend, Redis and PostgreSQL. Its free database is temporary; it is not an always-on production plan. Provide the final frontend origin and API URL instead of assuming generated service names or hard-coded example URLs will match.

The static frontend uses an absolute `VITE_API_BASE_URL`, so it needs backend CORS but no HTTP proxy. Its `/*` rewrite serves SPA routes. In contrast, Vercel uses an HTTP proxy plus a direct WebSocket URL.

## CV workers and persistence

Uploads are stored in `cv_uploads`; Redis tasks contain identifiers, not CV content. The API and every worker share `DATABASE_URL` and `REDIS_URL`. A shared filesystem is not required for queued uploads.

Workers claim tasks, renew leases and retry transient failures with backoff. A crashed worker's task can be reclaimed after its lease expires. Poll `GET /api/v1/candidates/async/{task_id}` before asking someone to upload again. Each additional process loads another model copy.

For a dedicated worker, use `python -m app.worker` and set `RUN_CV_WORKER_IN_API=false` on the API. See [the production runbook](backend/PRODUCTION_RUNBOOK.md) for queue inspection, backup and recovery.

## Verify a deployment

1. Record the deployed commit and migration revision.
2. Confirm `/api/v1/health` returns 200. Use this lightweight endpoint for the load-balancer probe.
3. Check `/api/v1/ready` separately. Investigate every degraded check; it returns 503 when dependencies are not ready.
4. Sign in with a test workspace, create a job, upload a synthetic CV and inspect a completed match and its evidence.
5. Confirm another workspace cannot access that job, CV, report or interview. Check foreign CORS origins are rejected.
6. Test invitation links and WebSockets against the actual frontend origin. Verify speech only after configuring its provider.
7. Restart the service and verify persisted data and queued work. Test wake-up behaviour if using Free.

A completed build is not a completed verification. Do not claim voice/video, AI quality, persistent storage or always-on availability based only on the login page.

## Local launch options

Manual development commands are in the [root README](README.md#run-locally). `docker compose up --build` starts the API and Redis; run the frontend separately. Stop the containers with `docker compose down` when finished.

The optional Windows launcher `scripts/run_demo.ps1` can start Ollama, Docker/Redis, the API and Vite. Read its options before use. `-NoOllama -NoRedis -SkipWarmup` avoids starting those model/container dependencies. Its default ports are 8017 and 5187. `-NoWait` leaves services running and prints a stop command; prefer the foreground lifecycle for a temporary test.

The full `docker-compose.prod.yml` is a separate PostgreSQL/Redis/worker/Ollama/nginx setup with larger resource needs. Review secrets, GPU assumptions, backups and host resources before running it.
