from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.router import api_router
from app.core.config import settings
from app.core.db import init_db
from app.core.logging import configure_logging, shutdown_logging
from app.core.redis import close_redis, get_redis
from app.core.security import RateLimitMiddleware, SecurityHeadersMiddleware

logger = logging.getLogger(__name__)


def _resolve_keep_alive_url() -> str | None:
    """
    Resolves the public URL used to keep Render free services warm.
    """
    if settings.keep_alive_url:
        return settings.keep_alive_url
    render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if render_host:
        return f"https://{render_host}{settings.api_prefix}/health"
    return None


def _should_run_keep_alive() -> bool:
    """
    Enables keep-alive where a public URL exists, unless it is switched off.
    """
    return settings.keep_alive_enabled and _resolve_keep_alive_url() is not None


def _within_working_hours(now: datetime) -> bool:
    """
    Tells whether keep-alive pings should run at this moment.
    """
    local = now.astimezone(timezone(timedelta(hours=settings.keep_alive_utc_offset_hours)))
    return (
        local.weekday() in settings.keep_alive_weekdays
        and settings.keep_alive_start_hour <= local.hour < settings.keep_alive_end_hour
    )


async def _keep_alive_worker() -> None:
    """
    Pings the public health endpoint in working hours to prevent Render idle spin-downs.
    """
    url = _resolve_keep_alive_url()
    if not url:
        logger.warning("Keep-alive enabled but no public URL is configured")
        return

    interval = max(settings.keep_alive_interval_seconds, 60.0)
    logger.info("Keep-alive scheduled every %.0f seconds via %s", interval, url)
    await asyncio.sleep(interval)
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        while True:
            if not _within_working_hours(datetime.now(UTC)):
                await asyncio.sleep(interval)
                continue
            try:
                response = await client.get(url)
                if response.is_success:
                    logger.debug("Keep-alive ping returned %s from %s", response.status_code, url)
                else:
                    logger.warning("Keep-alive ping returned %s from %s", response.status_code, url)
            except Exception:
                logger.warning("Keep-alive ping failed for %s", url, exc_info=True)
            await asyncio.sleep(interval)


async def _warm_embedding_model() -> None:
    """
    Loads the local embedding model at startup, off the event loop, so the first
    request is fast and a model that cannot load is reported in the startup log.
    """
    if settings.embedding_provider != "sentence-transformers":
        return
    from app.services.embedding import (
        embedding_runtime_status,
        get_multilingual_embedding_service,
        get_standard_embedding_service,
    )

    loader = get_multilingual_embedding_service if settings.use_multilingual_embedding else get_standard_embedding_service
    try:
        await asyncio.to_thread(loader)
    except Exception:
        logger.exception("Embedding model failed to load at startup")
        return
    for model, status in embedding_runtime_status().items():
        logger.info("Embedding model %s served by %s", model, status["active_provider"])


async def _ensure_initial_owner() -> None:
    """
    Ensures a configured owner account exists before serving requests.
    """
    from app.core.db import SessionLocal
    from app.services.auth import ensure_initial_owner

    async with SessionLocal() as session:
        owner = await ensure_initial_owner(session)
        if owner is not None:
            logger.info("Initial owner account is ready: %s", owner.email)


def _start_knowledge_sync() -> asyncio.Task | None:
    """
    Syncs the RAG knowledge base in the background so embedding never delays startup.
    """
    if not settings.rag_auto_seed:
        return None
    from app.services.rag import seed_knowledge_base_on_startup

    logger.info("RAG knowledge base sync started in background")
    return asyncio.create_task(seed_knowledge_base_on_startup())


# Background worker that processes CV uploads from the task queue
async def _cv_worker(stop_event: asyncio.Event | None = None) -> None:
    """
    Runs the queue consumer: up to CV_WORKER_CONCURRENCY tasks at a time in this process.
    """
    from app.services.cv_ingest import (
        discard_queued_upload,
        process_queued_cv,
        purge_orphaned_uploads,
        refine_skill_status,
    )
    from app.services.task_queue import run_cv_worker

    await run_cv_worker(
        process_queued_cv,
        refine_skill_status,
        cleanup_func=discard_queued_upload,
        janitor_func=purge_orphaned_uploads,
        stop_event=stop_event,
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    """
    Starts and stops application resources around the FastAPI lifespan.
    """
    configure_logging()
    try:
        settings.validate_runtime()
        await init_db()
        await _ensure_initial_owner()
        if settings.is_production and await get_redis() is None:
            raise RuntimeError("Redis is required for production CV task queueing")
        logger.info("Embedding provider: %s", settings.embedding_provider)
        await _warm_embedding_model()
        knowledge_task = _start_knowledge_sync()
        worker_task = asyncio.create_task(_cv_worker()) if settings.run_cv_worker_in_api else None
        keep_alive_task = asyncio.create_task(_keep_alive_worker()) if _should_run_keep_alive() else None
        if worker_task is None:
            logger.info("In-process CV worker disabled; expecting external worker service")
        elif settings.is_production:
            # CPU-bound CV parsing shares this process with requests; run
            # `python -m app.worker` separately and set RUN_CV_WORKER_IN_API=false.
            logger.warning(
                "CV worker is running inside the API process (concurrency %d)",
                settings.cv_worker_concurrency,
            )
        yield
        for task in (worker_task, keep_alive_task, knowledge_task):
            if task is None:
                continue
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    finally:
        await close_redis()
        try:
            from app.services.ollama_cross_encoder import get_ollama_cross_encoder

            await get_ollama_cross_encoder().close()
        except Exception:
            logger.debug("Cross-encoder cleanup skipped", exc_info=True)
        shutdown_logging()


# Tunnel domains are shared by every ngrok/localhost.run user, so trusting them with
# credentialed CORS lets any tunnel owner call the API as a logged-in user. They are
# opt-in (CORS_ALLOW_TUNNELS=true) and never honored in production.
TUNNEL_HOST_PATTERNS = ["*.ngrok-free.app", "*.ngrok-free.dev", "*.ngrok.io", "*.ngrok.app", "*.lhr.life"]
TUNNEL_ORIGIN_REGEX = r"https://([a-z0-9-]+\.)+(ngrok-free\.app|ngrok-free\.dev|ngrok\.io|ngrok\.app|lhr\.life)"
LOCAL_ORIGIN_REGEX = r"https?://(localhost|127\.0\.0\.1)(:\d+)?"


def _tunnels_allowed() -> bool:
    """
    Checks whether tunnel domains are opted in for this non-production run.
    """
    if settings.cors_allow_tunnels and settings.is_production:
        logger.warning("CORS_ALLOW_TUNNELS is ignored in production; list tunnel origins explicitly")
        return False
    return settings.cors_allow_tunnels


def _trusted_hosts() -> list[str]:
    """
    Returns configured hosts plus loopback, and tunnel wildcards only when opted in.
    """
    hosts = settings.trusted_hosts + ["localhost", "127.0.0.1"]
    if _tunnels_allowed():
        hosts += TUNNEL_HOST_PATTERNS
    return list(dict.fromkeys(hosts))


def _cors_origin_regex() -> str | None:
    """
    Returns the extra CORS origin pattern: any localhost port in development, plus
    tunnel domains only when opted in. Production relies on CORS_ORIGINS_STR alone.
    """
    if settings.is_production:
        return None
    if _tunnels_allowed():
        return f"({LOCAL_ORIGIN_REGEX})|({TUNNEL_ORIGIN_REGEX})"
    return LOCAL_ORIGIN_REGEX


def create_app() -> FastAPI:
    """
    Creates and configures the FastAPI application.
    """
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=_trusted_hosts())
    if settings.rate_limit_enabled:
        app.add_middleware(
            RateLimitMiddleware,
            requests=settings.rate_limit_requests,
            window_seconds=settings.rate_limit_window_seconds,
        )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_origin_regex=_cors_origin_regex(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix=settings.api_prefix)

    @app.get("/health", tags=["Health"])
    @app.get("/", tags=["Health"])
    async def root_health() -> dict[str, str]:
        """
        Root health check for load balancers and Render pings.
        """
        return {"status": "ok", "app": settings.app_name}

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        """
        Logs unhandled errors and returns a generic API error response.
        """
        logger.exception("Unhandled application error", extra={"path": request.url.path})
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    return app


app = create_app()
