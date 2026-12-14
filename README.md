# HR Recruiter Assistant

A recruiting workspace for turning CVs and job descriptions into evidence-based candidate comparisons. Recruiters can upload documents, review extracted skills, run explainable matching, and invite candidates to interviews.

Built with FastAPI, React and TypeScript. The matching pipeline combines explicit skill evidence with semantic similarity; an optional language model supports parsing and interview analysis. Scores assist a recruiter and are not hiring decisions.

[Public demo](https://ai-recruiter-assistant-tau.vercel.app) · [Run locally](#run-locally) · [Matching logic](#matching-decisions) · [Deployment](DEPLOYMENT.md) · [Backend](backend/README.md) · [Frontend](frontend/README.md)

![Candidate matching with required and optional skill evidence](docs/images/matching.jpg)

Synthetic CV data in the matching workspace.

## Try the project

1. Open the demo and create a test account. The API can take several minutes to wake up. If sign-in stalls, [run the app locally](#run-locally). Each account has its own recruiting workspace.
2. Create a job with a short description and required skills.
3. Upload a synthetic PDF, DOCX or TXT CV from **Candidates** or **Bulk Upload**.
4. Run matching and inspect the required-skill coverage, missing skills and score breakdown.
5. Start a text interview and review its result. Voice, video and email invitations need the services described below.

Use synthetic data when evaluating this public demo. It is a portfolio deployment, without an uptime or data-retention guarantee.

### Demo status

On 14 December 2026, the [API health check](https://ai-recruiter-assistant-tau.vercel.app/api/v1/health) returned HTTP 200 after startup. The [readiness check](https://ai-recruiter-assistant-tau.vercel.app/api/v1/ready) returned HTTP 503 with a `degraded` status. PostgreSQL, Redis and sentence-transformer embeddings passed their checks. The configured `rule` provider uses deterministic parsing and interview templates, which fails the production requirement for a language model.

The public demo illustrates the recruiting workflow. Live language generation, voice and video remain unverified on this deployment. The [hosting notes](DEPLOYMENT.md#availability-and-cost) cover cold starts and the free database's expiry. The [local setup](#run-locally) uses SQLite and can run without a hosted database.

## What it does

| Workflow | Implementation |
| --- | --- |
| CV intake | PDF/DOCX/TXT extraction, structured profiles, skills with supporting evidence, asynchronous bulk processing |
| Job matching | Required and optional skill coverage, embeddings, experience and seniority, bounded optional LLM reranking |
| Explanations | Component weights, missing skills, evidence and required-skill score caps |
| Interviews | Public invitation links, text answers and evaluation; optional speech and WebRTC interfaces |
| Reports | Candidate comparisons, interview results and saved score versions |
| Workspace access | JWT authentication and ownership checks for jobs, candidates, files, matches, interviews and reports |

English and Arabic extraction paths exist. Model choice affects language coverage and accuracy; bilingual support is not an accuracy guarantee.

## Design

```mermaid
flowchart LR
    UI[React workspace] --> API[FastAPI routes]
    API --> DB[(SQLAlchemy database)]
    API --> Queue[Redis CV queue]
    Queue --> Worker[CV ingestion worker]
    Worker --> DB
    API --> Match[Matching and evidence services]
    Match --> Embed[Embedding provider]
    API --> LLM[Optional language model]
```

Routes validate requests and enforce workspace access. Services parse documents, persist evidence and compute matches. Models and Alembic migrations define storage. The API and CV workers share the database and Redis; uploaded files are stored in the database so workers do not require a shared filesystem.

The current account model gives each registered user an `owner` role within an isolated workspace. Legacy candidate/recruiter/admin role names remain in compatibility interfaces; this is not a multi-role team administration system.

### Matching decisions

The default score weights are 55% required skills, 20% optional skills, 15% semantic similarity, 5% experience and 5% seniority. Required-skill coverage caps the final score. Optional LLM reranking can adjust it by at most five percentage points, subject to that cap.

Skill status distinguishes acquired, learning and absent evidence. RAG enrichment can grant capped partial credit for broader skills when concrete indicators support them. It does not treat an inferred skill as an explicit qualification.

The matching code follows that sequence: [`hybrid_matcher.py`](backend/app/services/hybrid_matcher.py) coordinates embeddings, scoring and reranking; [`skill_matching.py`](backend/app/services/skill_matching.py) checks explicit skills and their status; [`rag_skill_matching.py`](backend/app/services/rag_skill_matching.py) handles grounded partial credit. Pure score calculations live in [`matching_scoring.py`](backend/app/services/matching_scoring.py), and [`matching_types.py`](backend/app/services/matching_types.py) defines the result payloads shared by these steps.

## Run locally

Use Python 3.12 and Node.js 24. The commands below start a development configuration without a paid AI service. Run the backend and frontend in separate terminals.

```powershell
git clone https://github.com/jadAkeel/HR_recruiter_assistant.git
cd HR_recruiter_assistant/backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8017
```

```powershell
cd HR_recruiter_assistant/frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5187`. Vite forwards `/api` and WebSocket traffic to `127.0.0.1:8017`. API documentation is at `http://127.0.0.1:8017/docs`.

The example backend configuration uses SQLite, hash embeddings and rule-based parsing. Hash vectors are deterministic test fixtures, not semantic representations. Redis is optional only in development; the in-memory queue does not survive a restart. To test real semantic matching, configure `EMBEDDING_PROVIDER=sentence-transformers` and prefetch weights with `python scripts/download_models.py --skip-whisper`. Model downloads are off by default outside production unless explicitly enabled.

For Docker and the optional Windows launcher, see the [deployment guide](DEPLOYMENT.md#local-launch-options). Read the launcher's dependency-startup options before use.

## Checks

```powershell
cd backend
$env:HF_HUB_OFFLINE="1"
$env:ALLOW_MODEL_DOWNLOAD="false"
$env:LLM_PROVIDER="rule"
$env:EMBEDDING_PROVIDER="hash"
python -m pytest -q
python -m ruff check app
```

```powershell
cd frontend
npm test
npm run lint
npm run build
```

Backend tests cover authentication, workspace isolation, CV intake, queue retries, matching, scoring and reports. Offline tests use rule parsing and hash embeddings; passing them does not establish real-model accuracy. Benchmark scripts and their fixtures are separate tools for measuring model behaviour. See [`backend/README.md`](backend/README.md).

## Repository layout

```text
backend/app/api/          HTTP and WebSocket routes
backend/app/core/         Settings, database, security and dependencies
backend/app/models/       SQLAlchemy storage models
backend/app/schemas/      Request and response contracts
backend/app/services/     Parsing, evidence, matching, interviews and queues
backend/alembic/           Versioned database migrations
backend/tests/             Regression tests and synthetic fixtures
backend/scripts/           Model downloads, benchmarks and maintenance commands
frontend/src/              React pages, components, API client and types
scripts/                   Optional local launch and backup helpers
```

## Limits and operational requirements

- Matching quality depends on extraction, job descriptions and model configuration. Review evidence and false positives before relying on a score.
- PostgreSQL and Redis are required for production. SQLite, in-memory queues and hash embeddings are development tools.
- Password hashing covers the full input using bcrypt-sha256. Existing bcrypt hashes remain compatible and are upgraded after a successful login.
- JWT refresh issues new tokens but does not revoke an earlier refresh token. Logout clears the browser session; it is not server-side token revocation.
- OCR needs Tesseract and Poppler. Speech needs a configured provider; WebRTC needs supported browsers and network connectivity. These are separate from the text workflow.
- Start with a single CV worker on a small host. Each additional worker process loads its own model, increasing memory use. No production throughput or model-accuracy guarantee is claimed.
- Keep credentials in environment settings. Use synthetic applicant data in the public demo. Keep private CVs, database dumps and API keys out of source control.

## Maintainer

[Jad Akil](https://jadakeel.dev) · [GitHub](https://github.com/jadAkeel)

No license file is currently included. Contact the maintainer before redistributing the project under an assumed license.
