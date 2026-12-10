# Recruiter API and CV worker

FastAPI API with async SQLAlchemy persistence, Alembic migrations and Redis-backed CV processing. Routes live in `app/api`; domain behaviour lives in `app/services`.

## Development

Use Python 3.12. From this directory:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8017
```

The example environment uses SQLite, rule parsing and hash embeddings. These make local workflow tests possible without external AI services. `/docs` describes request and response contracts. `/api/v1/health` checks process liveness; `/api/v1/ready` checks dependencies and configured providers.

## Tests and model evaluation

```powershell
$env:HF_HUB_OFFLINE="1"
$env:ALLOW_MODEL_DOWNLOAD="false"
$env:LLM_PROVIDER="rule"
$env:EMBEDDING_PROVIDER="hash"
python -m pytest -q
python -m ruff check app
```

Tests use a separate SQLite database. Do not point test execution at an application database. Tests are sequential because several fixtures share that database and global settings.

For real embeddings, set `EMBEDDING_PROVIDER=sentence-transformers` and run `python scripts/download_models.py --skip-whisper`. `scripts/benchmark_rag_enrichment.py` and `scripts/benchmark_skill_status.py` evaluate their respective fixtures; inspect each command's `--help` before running model-dependent benchmarks. `_legacy_rag.py` is a benchmark baseline, not a second runtime matching pipeline.

## CV processing

Set `RUN_CV_WORKER_IN_API=false` when running `python -m app.worker` separately. The API and worker must share PostgreSQL and Redis. Uploaded binaries are kept in the database until processing, with leases, retry backoff and task status. A separate worker is preferable for sustained workloads; model memory grows with the process count.

Run `alembic upgrade head` before serving an existing deployment. Review backups and the [production runbook](PRODUCTION_RUNBOOK.md) before migrations, restores or backfills.

## Optional integrations

LLM generation supports Ollama or OpenAI. Email invitations use `SMTP_*` and `APP_BASE_URL`; leave SMTP unset during local tests unless sending is intended. Speech, OCR and WebRTC have additional provider or system requirements. See the [deployment guide](../DEPLOYMENT.md).
