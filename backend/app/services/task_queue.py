"""
CV task queue with at-least-once delivery, bounded concurrency and retries.

Redis keys:
  task_queue:cvs              queued tasks (LPUSH, claimed from the right: FIFO)
  task_queue:cvs:processing   claimed tasks; each holds a lease key while it runs
  task_queue:cvs:delayed      ZSET of tasks waiting for a retry, scored by due time
  task_queue:cvs:dead         the last DEAD_LETTER_LIMIT tasks that failed for good
  task_lease:<id>             worker id holding the task; expires unless renewed
  task_result:<id>            task state: queued / processing / completed / failed
  task_owner:<id>             user who created the task; the only one who may read it

A Lua script moves a task to the processing list and sets its lease atomically, so
exactly one worker holds each task. If that worker dies, the lease expires and any
worker's reaper re-queues the task (counting an attempt). A worker that stalls past
its lease can therefore run a task twice; CV processing is idempotent
(app.services.candidate_store), so that repeats work without duplicating data.

Transient failures (connections, timeouts, a locked database) are retried with
exponential backoff up to cv_task_max_attempts; anything else fails at once. Clients
only ever see a safe error message; details stay in the logs.

Without Redis (development only) the same state machine runs in process memory.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import socket
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.core.config import settings
from app.core.redis import get_redis

logger = logging.getLogger(__name__)

TASK_QUEUE_KEY = "task_queue:cvs"
PROCESSING_KEY = f"{TASK_QUEUE_KEY}:processing"
DELAYED_KEY = f"{TASK_QUEUE_KEY}:delayed"
DEAD_LETTER_KEY = f"{TASK_QUEUE_KEY}:dead"
TASK_RESULT_PREFIX = "task_result:"
TASK_OWNER_PREFIX = "task_owner:"
TASK_LEASE_PREFIX = "task_lease:"
TASK_OWNER_TTL_SECONDS = 24 * 60 * 60
TASK_RESULT_TTL_SECONDS = 60 * 60
DEAD_LETTER_LIMIT = 1000

QUEUED = "queued"
PROCESSING = "processing"
COMPLETED = "completed"
FAILED = "failed"

ProcessFunc = Callable[..., Awaitable[dict[str, Any]]]
RefineFunc = Callable[..., Awaitable[dict[str, Any]]]
CleanupFunc = Callable[[dict[str, Any]], Awaitable[None]]
JanitorFunc = Callable[[], Awaitable[Any]]
SKILL_STATUS_TASK = "skill_status_refinement"

GENERIC_FAILURE_MESSAGE = "CV processing failed. Please upload the file again."

# In-memory fallback when Redis is unavailable (development only).
_in_memory_tasks: dict[str, dict[str, Any]] = {}  # queued, in FIFO order
_in_memory_processing: dict[str, tuple[dict[str, Any], float, str]] = {}  # task, lease expiry, worker
_in_memory_delayed: dict[str, tuple[float, dict[str, Any]]] = {}
_in_memory_dead: list[dict[str, Any]] = []
_in_memory_results: dict[str, dict[str, Any]] = {}
_in_memory_task_owners: dict[str, str] = {}
# Warn once, not once per queued CV, that the in-memory fallback is in use.
_memory_fallback_warned = False


# ---------------------------------------------------------------------------
# Error classification
# ---------------------------------------------------------------------------

class PermanentTaskError(Exception):
    """A failure that repeats on every attempt (unreadable file, missing upload)."""

    def __init__(self, user_message: str, *, code: str = "invalid_cv") -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.code = code


class TransientTaskError(Exception):
    """A failure worth retrying (a dependency was briefly unavailable)."""


def is_transient_error(exc: BaseException) -> bool:
    """
    Returns True for failures a retry can fix: lost connections, timeouts, and
    database locks or disconnects. Validation and programming errors are permanent.
    """
    if isinstance(exc, TransientTaskError):
        return True
    if isinstance(exc, PermanentTaskError):
        return False
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError)):
        return True
    try:
        from sqlalchemy import exc as sa_exc

        if isinstance(exc, (sa_exc.OperationalError, sa_exc.InterfaceError, sa_exc.TimeoutError)):
            return True
        if isinstance(exc, sa_exc.DBAPIError) and exc.connection_invalidated:
            return True
    except ImportError:  # pragma: no cover
        pass
    try:
        from redis import exceptions as redis_exc

        if isinstance(exc, (redis_exc.ConnectionError, redis_exc.TimeoutError)):
            return True
    except ImportError:  # pragma: no cover
        pass
    try:
        import httpx

        if isinstance(exc, httpx.TransportError):
            return True
    except ImportError:  # pragma: no cover
        pass
    return False


def public_error(exc: BaseException) -> tuple[str, str]:
    """
    Returns the (error_code, message) a client may see for a failed task.
    """
    if isinstance(exc, PermanentTaskError):
        return exc.code, exc.user_message
    return "processing_failed", GENERIC_FAILURE_MESSAGE


def retry_delay_seconds(failed_attempts: int) -> float:
    """
    Exponential backoff with +/-20% jitter: base, 2*base, 4*base ... capped.
    """
    base = max(0.0, settings.cv_task_retry_base_seconds)
    delay = min(settings.cv_task_retry_max_seconds, base * (2 ** max(0, failed_attempts - 1)))
    return delay * random.uniform(0.8, 1.2)


# ---------------------------------------------------------------------------
# Brokers
# ---------------------------------------------------------------------------

@dataclass
class ClaimedTask:
    task: dict[str, Any]
    raw: str | None = None  # exact Redis list entry, needed to remove it

    @property
    def task_id(self) -> str:
        return self.task["task_id"]


def _state(task: dict[str, Any], status: str, **extra: Any) -> dict[str, Any]:
    """
    Builds the stored task state a client polls.
    """
    return {
        "task_id": task["task_id"],
        "status": status,
        "attempts": int(task.get("attempts", 0)),
        "max_attempts": max(1, settings.cv_task_max_attempts),
        **extra,
    }


_CLAIM_LUA = """
local raw = redis.call('RPOPLPUSH', KEYS[1], KEYS[2])
if not raw then return false end
local ok, task = pcall(cjson.decode, raw)
if (not ok) or type(task) ~= 'table' or not task['task_id'] then
  redis.call('LREM', KEYS[2], 1, raw)
  redis.call('LPUSH', KEYS[3], raw)
  return {'invalid', raw}
end
redis.call('SET', ARGV[2] .. task['task_id'], ARGV[1], 'PX', ARGV[3])
return {'ok', raw}
"""

_RENEW_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""

# Moves an abandoned task (no lease) out of the processing list; only one caller wins.
_REAP_LUA = """
if redis.call('EXISTS', KEYS[2]) == 1 then return 0 end
if redis.call('LREM', KEYS[1], 1, ARGV[1]) == 0 then return 0 end
redis.call('RPUSH', KEYS[3], ARGV[2])
return 1
"""

_PROMOTE_LUA = """
local due = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, ARGV[2])
local moved = 0
for _, raw in ipairs(due) do
  if redis.call('ZREM', KEYS[1], raw) == 1 then
    redis.call('LPUSH', KEYS[2], raw)
    moved = moved + 1
  end
end
return moved
"""


def _lease_ms() -> int:
    return max(1000, int(settings.cv_task_lease_seconds * 1000))


class RedisBroker:
    """Queue state machine on Redis, shared by every API and worker process."""

    def __init__(self, redis: Any) -> None:
        self.r = redis
        self._claim = redis.register_script(_CLAIM_LUA)
        self._renew = redis.register_script(_RENEW_LUA)
        self._reap = redis.register_script(_REAP_LUA)
        self._promote = redis.register_script(_PROMOTE_LUA)

    async def claim(self, worker_id: str) -> ClaimedTask | None:
        reply = await self._claim(
            keys=[TASK_QUEUE_KEY, PROCESSING_KEY, DEAD_LETTER_KEY],
            args=[worker_id, TASK_LEASE_PREFIX, _lease_ms()],
        )
        if not reply:
            return None
        kind, raw = reply[0], reply[1]
        if kind != "ok":
            logger.error("Discarded malformed queue entry to the dead-letter list")
            return None
        return ClaimedTask(json.loads(raw), raw)

    async def renew(self, claimed: ClaimedTask, worker_id: str) -> bool:
        return bool(await self._renew(keys=[f"{TASK_LEASE_PREFIX}{claimed.task_id}"], args=[worker_id, _lease_ms()]))

    async def set_state(self, task: dict[str, Any], state: dict[str, Any], ttl: int = TASK_OWNER_TTL_SECONDS) -> None:
        await self.r.setex(f"{TASK_RESULT_PREFIX}{task['task_id']}", ttl, json.dumps(state))

    async def _settle(self, claimed: ClaimedTask, state: dict[str, Any], ttl: int, extra: Callable[[Any], None]) -> None:
        """
        Atomically writes the task state, runs extra queue moves, and releases the task.
        """
        task_id = claimed.task_id
        async with self.r.pipeline(transaction=True) as pipe:
            pipe.setex(f"{TASK_RESULT_PREFIX}{task_id}", ttl, json.dumps(state))
            owner = claimed.task.get("created_by_user_id")
            if owner:
                pipe.setex(f"{TASK_OWNER_PREFIX}{task_id}", max(ttl, TASK_RESULT_TTL_SECONDS), owner)
            extra(pipe)
            pipe.lrem(PROCESSING_KEY, 1, claimed.raw)
            pipe.delete(f"{TASK_LEASE_PREFIX}{task_id}")
            await pipe.execute()

    async def complete(self, claimed: ClaimedTask, state: dict[str, Any]) -> None:
        await self._settle(claimed, state, TASK_RESULT_TTL_SECONDS, lambda pipe: None)

    async def fail(self, claimed: ClaimedTask, state: dict[str, Any]) -> None:
        dead = json.dumps({**claimed.task, "error": state.get("error_code"), "failed_at": time.time()})

        def to_dead(pipe: Any) -> None:
            pipe.lpush(DEAD_LETTER_KEY, dead)
            pipe.ltrim(DEAD_LETTER_KEY, 0, DEAD_LETTER_LIMIT - 1)

        await self._settle(claimed, state, TASK_RESULT_TTL_SECONDS, to_dead)

    async def retry(self, claimed: ClaimedTask, task: dict[str, Any], due: float, state: dict[str, Any]) -> None:
        raw = json.dumps(task)
        await self._settle(claimed, state, TASK_OWNER_TTL_SECONDS, lambda pipe: pipe.zadd(DELAYED_KEY, {raw: due}))

    async def requeue(self, claimed: ClaimedTask) -> None:
        """
        Puts an unfinished task back at the front of the queue (graceful shutdown).
        """
        await self._settle(
            claimed,
            _state(claimed.task, QUEUED),
            TASK_OWNER_TTL_SECONDS,
            lambda pipe: pipe.rpush(TASK_QUEUE_KEY, claimed.raw),
        )

    async def promote_due(self, now: float | None = None) -> int:
        return int(await self._promote(keys=[DELAYED_KEY, TASK_QUEUE_KEY], args=[now or time.time(), 100]))

    async def reap(self) -> int:
        """
        Re-queues tasks whose worker stopped renewing the lease; exhausted tasks fail.
        """
        reaped = 0
        for raw in await self.r.lrange(PROCESSING_KEY, 0, -1):
            try:
                task = json.loads(raw)
                task_id = task["task_id"]
            except (ValueError, KeyError, TypeError):
                continue
            task = {**task, "attempts": int(task.get("attempts", 0)) + 1}
            exhausted = task["attempts"] >= max(1, settings.cv_task_max_attempts)
            target = DEAD_LETTER_KEY if exhausted else TASK_QUEUE_KEY
            moved = await self._reap(
                keys=[PROCESSING_KEY, f"{TASK_LEASE_PREFIX}{task_id}", target],
                args=[raw, json.dumps(task)],
            )
            if not moved:
                continue
            reaped += 1
            if exhausted:
                logger.error("Task abandoned by its worker too many times; marked failed", extra={"task_id": task_id})
                await self.set_state(task, _state(task, FAILED, error_code="processing_failed", error=GENERIC_FAILURE_MESSAGE), TASK_RESULT_TTL_SECONDS)
            else:
                logger.warning("Re-queued task abandoned by a stopped worker", extra={"task_id": task_id})
                await self.set_state(task, _state(task, QUEUED))
        return reaped

    async def publish(self, message: dict[str, Any]) -> None:
        await self.r.publish("cv:notifications", json.dumps(message))


class MemoryBroker:
    """The same state machine in process memory, for development without Redis."""

    async def claim(self, worker_id: str) -> ClaimedTask | None:
        if not _in_memory_tasks:
            return None
        task_id = next(iter(_in_memory_tasks))
        task = _in_memory_tasks.pop(task_id)
        _in_memory_processing[task_id] = (task, time.monotonic() + settings.cv_task_lease_seconds, worker_id)
        return ClaimedTask(task)

    async def renew(self, claimed: ClaimedTask, worker_id: str) -> bool:
        entry = _in_memory_processing.get(claimed.task_id)
        if entry is None or entry[2] != worker_id:
            return False
        _in_memory_processing[claimed.task_id] = (entry[0], time.monotonic() + settings.cv_task_lease_seconds, worker_id)
        return True

    async def set_state(self, task: dict[str, Any], state: dict[str, Any], ttl: int = TASK_OWNER_TTL_SECONDS) -> None:
        _in_memory_results[task["task_id"]] = state

    async def complete(self, claimed: ClaimedTask, state: dict[str, Any]) -> None:
        _in_memory_processing.pop(claimed.task_id, None)
        _in_memory_results[claimed.task_id] = state

    async def fail(self, claimed: ClaimedTask, state: dict[str, Any]) -> None:
        _in_memory_processing.pop(claimed.task_id, None)
        _in_memory_results[claimed.task_id] = state
        _in_memory_dead.append({**claimed.task, "error": state.get("error_code")})
        del _in_memory_dead[:-DEAD_LETTER_LIMIT]

    async def retry(self, claimed: ClaimedTask, task: dict[str, Any], due: float, state: dict[str, Any]) -> None:
        _in_memory_processing.pop(claimed.task_id, None)
        _in_memory_delayed[claimed.task_id] = (due, task)
        _in_memory_results[claimed.task_id] = state

    async def requeue(self, claimed: ClaimedTask) -> None:
        _in_memory_processing.pop(claimed.task_id, None)
        waiting = list(_in_memory_tasks.items())
        _in_memory_tasks.clear()  # in place: the dict is shared module state
        _in_memory_tasks[claimed.task_id] = claimed.task
        _in_memory_tasks.update(waiting)
        _in_memory_results[claimed.task_id] = _state(claimed.task, QUEUED)

    async def promote_due(self, now: float | None = None) -> int:
        now = now or time.time()
        due = [task_id for task_id, (when, _) in _in_memory_delayed.items() if when <= now]
        for task_id in due:
            _in_memory_tasks[task_id] = _in_memory_delayed.pop(task_id)[1]
        return len(due)

    async def reap(self) -> int:
        now = time.monotonic()
        expired = [task_id for task_id, (_, expiry, _) in _in_memory_processing.items() if expiry <= now]
        for task_id in expired:
            task = _in_memory_processing.pop(task_id)[0]
            task = {**task, "attempts": int(task.get("attempts", 0)) + 1}
            if task["attempts"] >= max(1, settings.cv_task_max_attempts):
                _in_memory_results[task_id] = _state(task, FAILED, error_code="processing_failed", error=GENERIC_FAILURE_MESSAGE)
                _in_memory_dead.append(task)
            else:
                _in_memory_tasks[task_id] = task
                _in_memory_results[task_id] = _state(task, QUEUED)
        return len(expired)

    async def publish(self, message: dict[str, Any]) -> None:
        return None


_memory_broker = MemoryBroker()


def _warn_memory_fallback() -> None:
    global _memory_fallback_warned
    if not _memory_fallback_warned:
        logger.warning("Redis not available, storing tasks in memory (they are lost on restart)")
        _memory_fallback_warned = True


# ---------------------------------------------------------------------------
# Producer API (used by the web process)
# ---------------------------------------------------------------------------

async def enqueue_cv_processing(
    cv_text: str | None,
    file_name: str,
    use_llm: bool = False,
    file_path: str | None = None,
    task_id: str | None = None,
    created_by_user_id: str | None = None,
    upload_stored: bool = False,
) -> str:
    """
    Queues a CV processing task and returns its task ID. The CV content itself is
    stored in the database (upload_stored=True); the task only references it.
    """
    if settings.is_production and not created_by_user_id:
        raise RuntimeError("CV processing tasks require an owner in production")

    task_id = task_id or str(uuid.uuid4())
    task = {
        "task_id": task_id,
        "cv_text": cv_text,
        "file_name": file_name,
        "use_llm": use_llm,
        "file_path": file_path,
        "upload_stored": upload_stored,
        "created_by_user_id": created_by_user_id,
        "attempts": 0,
        "status": QUEUED,
    }
    state = _state(task, QUEUED)
    r = await get_redis()
    if r:
        async with r.pipeline(transaction=True) as pipe:
            if created_by_user_id:
                pipe.setex(f"{TASK_OWNER_PREFIX}{task_id}", TASK_OWNER_TTL_SECONDS, created_by_user_id)
            pipe.setex(f"{TASK_RESULT_PREFIX}{task_id}", TASK_OWNER_TTL_SECONDS, json.dumps(state))
            pipe.lpush(TASK_QUEUE_KEY, json.dumps(task))
            await pipe.execute()
    else:
        if settings.is_production:
            raise RuntimeError("Redis is required for CV task queueing in production")
        _warn_memory_fallback()
        _in_memory_tasks[task_id] = task
        _in_memory_results[task_id] = state
        if created_by_user_id:
            _in_memory_task_owners[task_id] = created_by_user_id
    return task_id


async def enqueue_skill_status_refinement(
    candidate_id: str,
    raw_text_hash: str,
    created_by_user_id: str | None = None,
) -> str:
    """
    Queues the background LLM pass over a candidate's unresolved skill sentences on
    the same queue (and worker) as CV processing.
    """
    task_id = str(uuid.uuid4())
    task = {
        "task_id": task_id,
        "type": SKILL_STATUS_TASK,
        "candidate_id": candidate_id,
        "raw_text_hash": raw_text_hash,
        "created_by_user_id": created_by_user_id,
        "attempts": 0,
        "status": QUEUED,
    }
    r = await get_redis()
    if r:
        try:
            await r.lpush(TASK_QUEUE_KEY, json.dumps(task))
            return task_id
        except Exception:
            if settings.is_production:
                raise
            logger.warning("Redis push failed; queueing skill status refinement in memory")
    elif settings.is_production:
        raise RuntimeError("Redis is required for task queueing in production")
    _in_memory_tasks[task_id] = task
    return task_id


_PENDING = "pending"  # unknown task, or one the caller does not own


async def get_task_result(task_id: str, owner_user_id: str) -> dict[str, Any] | None:
    """
    Returns the state of a CV task, or None when it is unknown or not the caller's.
    """
    r = await get_redis()
    if r:
        owner = await r.get(f"{TASK_OWNER_PREFIX}{task_id}")
        if owner != owner_user_id:
            return None
        result = await r.get(f"{TASK_RESULT_PREFIX}{task_id}")
        return json.loads(result) if result else None
    if _in_memory_task_owners.get(task_id) != owner_user_id:
        return None
    return _in_memory_results.get(task_id)


async def get_task_results(task_ids: list[str], owner_user_id: str) -> dict[str, dict[str, Any]]:
    """
    Returns several CV task states in one backend request. Tasks the caller does not
    own look exactly like unknown ones.
    """
    r = await get_redis()
    if r:
        owner_keys = [f"{TASK_OWNER_PREFIX}{task_id}" for task_id in task_ids]
        result_keys = [f"{TASK_RESULT_PREFIX}{task_id}" for task_id in task_ids]
        owners = await r.mget(*owner_keys)
        values = await r.mget(*result_keys)
        return {
            task_id: (
                json.loads(value)
                if owner == owner_user_id and value
                else {"task_id": task_id, "status": _PENDING}
            )
            for task_id, owner, value in zip(task_ids, owners, values)
        }
    return {
        task_id: (
            _in_memory_results.get(task_id, {"task_id": task_id, "status": _PENDING})
            if _in_memory_task_owners.get(task_id) == owner_user_id
            else {"task_id": task_id, "status": _PENDING}
        )
        for task_id in task_ids
    }


# ---------------------------------------------------------------------------
# Consumer (worker)
# ---------------------------------------------------------------------------

async def _run_task(task: dict[str, Any], process_func: ProcessFunc, refine_func: RefineFunc | None) -> dict[str, Any]:
    """
    Runs one queued task with the handler for its type.
    """
    if task.get("type") == SKILL_STATUS_TASK:
        if refine_func is None:
            return {"status": "skipped", "reason": "no skill status handler"}
        return await refine_func(
            candidate_id=task["candidate_id"],
            raw_text_hash=task.get("raw_text_hash"),
        )
    return await process_func(
        cv_text=task.get("cv_text"),
        file_name=task["file_name"],
        use_llm=task.get("use_llm", True),
        file_path=task.get("file_path"),
        created_by_user_id=task.get("created_by_user_id"),
        task_id=task["task_id"],
    )


def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


class CVWorker:
    """
    Claims tasks while fewer than `concurrency` are running in this process, so the
    number of in-flight tasks never exceeds the limit and nothing is buffered.
    """

    def __init__(
        self,
        broker: RedisBroker | MemoryBroker,
        process_func: ProcessFunc,
        refine_func: RefineFunc | None = None,
        *,
        cleanup_func: CleanupFunc | None = None,
        janitor_func: JanitorFunc | None = None,
        concurrency: int | None = None,
        worker_id: str | None = None,
    ) -> None:
        self.broker = broker
        self.process_func = process_func
        self.refine_func = refine_func
        self.cleanup_func = cleanup_func
        self.janitor_func = janitor_func
        self.concurrency = max(1, concurrency or settings.cv_worker_concurrency)
        self.worker_id = worker_id or new_worker_id()
        self.running: set[asyncio.Task] = set()
        self._slots = asyncio.Semaphore(self.concurrency)

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        stop_event = stop_event or asyncio.Event()
        maintenance = asyncio.create_task(self._maintenance(stop_event))
        logger.info(
            "CV queue worker started",
            extra={"worker_id": self.worker_id, "concurrency": self.concurrency, "broker": type(self.broker).__name__},
        )
        try:
            while not stop_event.is_set():
                if not await self._acquire_slot(stop_event):
                    break
                try:
                    claimed = await self.broker.claim(self.worker_id)
                except Exception:
                    self._slots.release()
                    logger.exception("Claiming a task failed")
                    await _wait(stop_event, settings.cv_task_poll_interval_seconds)
                    continue
                if claimed is None:
                    self._slots.release()
                    await _wait(stop_event, settings.cv_task_poll_interval_seconds)
                    continue
                job = asyncio.create_task(self._execute(claimed))
                self.running.add(job)
                job.add_done_callback(self._job_done)
            await self._drain()
        finally:
            maintenance.cancel()
            for job in list(self.running):
                job.cancel()
            await asyncio.gather(maintenance, *self.running, return_exceptions=True)

    async def _acquire_slot(self, stop_event: asyncio.Event) -> bool:
        """
        Waits for a free slot; returns False (holding none) if asked to stop first.
        """
        acquire = asyncio.create_task(self._slots.acquire())
        stop = asyncio.create_task(stop_event.wait())
        try:
            await asyncio.wait({acquire, stop}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
        if not acquire.done():
            acquire.cancel()
        try:
            await acquire
        except asyncio.CancelledError:
            return False
        if stop_event.is_set():
            self._slots.release()
            return False
        return True

    def _job_done(self, job: asyncio.Task) -> None:
        self.running.discard(job)
        self._slots.release()

    async def _drain(self) -> None:
        """
        On a graceful stop, lets running tasks finish within the grace period; the
        rest are cancelled and re-queued by _execute.
        """
        if self.running:
            await asyncio.wait(set(self.running), timeout=max(0.0, settings.cv_worker_shutdown_grace_seconds))

    async def _maintenance(self, stop_event: asyncio.Event) -> None:
        interval = max(0.2, min(5.0, settings.cv_task_lease_seconds / 3))
        next_janitor = 0.0
        while not stop_event.is_set():
            try:
                await self.broker.promote_due()
                await self.broker.reap()
                if self.janitor_func and time.monotonic() >= next_janitor:
                    next_janitor = time.monotonic() + 3600
                    await self.janitor_func()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Queue maintenance failed")
            await _wait(stop_event, interval)

    async def _heartbeat(self, claimed: ClaimedTask) -> None:
        interval = max(0.1, settings.cv_task_lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            try:
                if not await self.broker.renew(claimed, self.worker_id):
                    logger.warning("Lost the lease on a running task; it may run again", extra={"task_id": claimed.task_id})
                    return
            except Exception:
                logger.warning("Lease renewal failed", extra={"task_id": claimed.task_id}, exc_info=True)

    async def _execute(self, claimed: ClaimedTask) -> None:
        task = claimed.task
        is_cv = task.get("type") != SKILL_STATUS_TASK
        heartbeat = asyncio.create_task(self._heartbeat(claimed))
        try:
            await self.broker.set_state(task, _state(task, PROCESSING, worker=self.worker_id))
            if is_cv:
                logger.info("Processing CV task", extra={"task_id": claimed.task_id, "attempt": int(task.get("attempts", 0)) + 1})
            result = await _run_task(task, self.process_func, self.refine_func)
        except asyncio.CancelledError:
            try:
                await asyncio.shield(self.broker.requeue(claimed))
            except Exception:
                logger.warning("Could not re-queue a cancelled task; its lease will expire", extra={"task_id": claimed.task_id})
            raise
        except Exception as exc:
            await self._handle_failure(claimed, exc, is_cv)
        else:
            state = {**result, **_state(task, COMPLETED, worker=self.worker_id)}
            if not is_cv:
                state["refinement_status"] = result.get("status")
                logger.info("Skill status refinement task finished", extra={"task_id": claimed.task_id, **result})
            await self.broker.complete(claimed, state)
            if is_cv:
                await self._notify(task, {
                    "type": "cv_processed",
                    "candidate_id": result.get("candidate_id"),
                    "full_name": result.get("full_name"),
                    "email": result.get("email"),
                    "skills": result.get("skills", []),
                    "status": COMPLETED,
                })
        finally:
            heartbeat.cancel()

    async def _handle_failure(self, claimed: ClaimedTask, exc: Exception, is_cv: bool) -> None:
        task = claimed.task
        failed_attempts = int(task.get("attempts", 0)) + 1
        transient = is_transient_error(exc)
        if transient and failed_attempts < max(1, settings.cv_task_max_attempts):
            delay = retry_delay_seconds(failed_attempts)
            retried = {**task, "attempts": failed_attempts}
            logger.warning(
                "Task failed with a transient error; retrying",
                extra={"task_id": claimed.task_id, "attempt": failed_attempts, "retry_in": round(delay, 1), "error_type": type(exc).__name__},
            )
            await self.broker.retry(claimed, retried, time.time() + delay, _state(retried, QUEUED, retry_in_seconds=round(delay, 1)))
            return

        code, message = public_error(exc)
        logger.error(
            "Task failed permanently" if not transient else "Task failed after exhausting retries",
            extra={"task_id": claimed.task_id, "attempts": failed_attempts, "error_type": type(exc).__name__},
            exc_info=not isinstance(exc, PermanentTaskError),
        )
        failed = {**task, "attempts": failed_attempts}
        await self.broker.fail(claimed, _state(failed, FAILED, error_code=code, error=message, worker=self.worker_id))
        if is_cv:
            if self.cleanup_func:
                try:
                    await self.cleanup_func(task)
                except Exception:
                    logger.warning("Upload cleanup failed", extra={"task_id": claimed.task_id}, exc_info=True)
            await self._notify(task, {"type": "cv_failed", "error": message, "status": FAILED})

    async def _notify(self, task: dict[str, Any], message: dict[str, Any]) -> None:
        try:
            await self.broker.publish({
                "created_by_user_id": task.get("created_by_user_id"),
                "task_id": task["task_id"],
                **message,
            })
        except Exception:
            logger.debug("Task notification failed", exc_info=True)


async def _wait(stop_event: asyncio.Event, seconds: float) -> None:
    """
    Sleeps up to `seconds`, waking early when the worker is asked to stop.
    """
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=max(0.01, seconds))
    except asyncio.TimeoutError:
        pass


async def get_broker() -> RedisBroker | MemoryBroker:
    """
    Returns the Redis broker, or the in-memory one in development without Redis.
    """
    r = await get_redis()
    if r is not None:
        return RedisBroker(r)
    if settings.is_production:
        raise RuntimeError("Redis is required for the CV worker in production")
    logger.warning("Redis not available, CV worker starting with in-memory queue only")
    return _memory_broker


async def run_cv_worker(
    process_func: ProcessFunc,
    refine_func: RefineFunc | None = None,
    *,
    cleanup_func: CleanupFunc | None = None,
    janitor_func: JanitorFunc | None = None,
    concurrency: int | None = None,
    stop_event: asyncio.Event | None = None,
) -> None:
    """
    Processes queued CV tasks, and skill status refinement tasks when a refine_func
    is given, with at most `concurrency` (CV_WORKER_CONCURRENCY) at a time.
    """
    broker = await get_broker()
    worker = CVWorker(
        broker,
        process_func,
        refine_func,
        cleanup_func=cleanup_func,
        janitor_func=janitor_func,
        concurrency=concurrency,
    )
    await worker.run(stop_event)
