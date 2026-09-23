"""
Standalone CV queue worker.

    python -m app.worker                  one process, CV_WORKER_CONCURRENCY tasks at a time
    python -m app.worker --processes 4    four OS processes consuming the same Redis queue

Each process is an independent consumer with its own event loop, so CPU-bound
parsing runs in parallel across processes; within a process, concurrent tasks only
overlap their I/O. Running more worker replicas (docker compose --scale worker=N,
more Render instances) scales the same way. SIGTERM/SIGINT stop claiming, let
running tasks finish within CV_WORKER_SHUTDOWN_GRACE_SECONDS, and re-queue the rest.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import multiprocessing
import signal
from typing import Sequence

from app.core.config import settings
from app.core.db import init_db
from app.core.logging import configure_logging, shutdown_logging
from app.core.redis import close_redis, get_redis
from app.main import _cv_worker, _start_knowledge_sync, _warm_embedding_model

logger = logging.getLogger(__name__)


def _install_stop_handlers(stop_event: asyncio.Event) -> None:
    """
    Sets the stop event on SIGTERM/SIGINT so the worker drains instead of dying mid-task.
    """
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError, ValueError):  # Windows event loops
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop_event.set))


async def run(*, init_database: bool = True, stop_event: asyncio.Event | None = None) -> None:
    """
    Runs one CV worker process until it is asked to stop.
    """
    configure_logging()
    stop_event = stop_event or asyncio.Event()
    _install_stop_handlers(stop_event)
    knowledge_task: asyncio.Task | None = None
    try:
        settings.validate_runtime()
        if init_database:
            await init_db()
        if settings.is_production and await get_redis() is None:
            raise RuntimeError("Redis is required for production CV worker")
        await _warm_embedding_model()
        logger.info(
            "Starting standalone CV worker",
            extra={"concurrency": settings.cv_worker_concurrency},
        )
        knowledge_task = _start_knowledge_sync() if init_database else None
        await _cv_worker(stop_event)
    finally:
        if knowledge_task is not None:
            knowledge_task.cancel()
            await asyncio.gather(knowledge_task, return_exceptions=True)
        await close_redis()
        shutdown_logging()


def _child_main() -> None:
    """
    Entry point of a spawned worker process (schema already prepared by the parent).
    """
    asyncio.run(run(init_database=False))


async def _prepare() -> None:
    """
    Creates or upgrades the schema once, before child processes start.
    """
    configure_logging()
    try:
        settings.validate_runtime()
        await init_db()
        knowledge = _start_knowledge_sync()
        if knowledge is not None:
            await knowledge
    finally:
        shutdown_logging()


def run_processes(count: int) -> None:
    """
    Starts `count` independent worker processes and waits for them. SIGTERM/SIGINT on
    the parent is forwarded, so each child drains gracefully (on Windows, terminate()
    is a hard stop and abandoned tasks are re-queued once their lease expires).
    """
    asyncio.run(_prepare())
    context = multiprocessing.get_context("spawn")
    processes = [context.Process(target=_child_main, name=f"cv-worker-{index}") for index in range(count)]
    for process in processes:
        process.start()
    print(f"Started {count} CV worker processes: {[process.pid for process in processes]}", flush=True)

    def _forward(signum, _frame) -> None:
        for process in processes:
            if process.is_alive():
                process.terminate()

    signal.signal(signal.SIGTERM, _forward)
    try:
        for process in processes:
            process.join()
    except KeyboardInterrupt:  # children got the same Ctrl+C and are draining
        for process in processes:
            process.join(timeout=settings.cv_worker_shutdown_grace_seconds + 5)
            if process.is_alive():
                process.terminate()


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the CV queue worker.")
    parser.add_argument(
        "--processes",
        type=int,
        default=settings.cv_worker_processes,
        help="Number of OS processes (default: CV_WORKER_PROCESSES)",
    )
    args = parser.parse_args(argv)
    if args.processes > 1:
        run_processes(args.processes)
    else:
        asyncio.run(run())


if __name__ == "__main__":
    main()
