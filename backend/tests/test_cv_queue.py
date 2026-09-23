"""
Queue semantics on a fake Redis (fakeredis with Lua): single delivery, bounded
concurrency, crash recovery, retries, dead-lettering, isolation and shutdown.
"""
import asyncio
import json
import time

import fakeredis
import pytest

from app.core.config import settings
from app.services import task_queue
from app.services.task_queue import (
    COMPLETED,
    DEAD_LETTER_KEY,
    FAILED,
    PROCESSING_KEY,
    QUEUED,
    TASK_QUEUE_KEY,
    CVWorker,
    PermanentTaskError,
    RedisBroker,
    is_transient_error,
)


@pytest.fixture
def fake_redis(monkeypatch):
    """
    Points the queue at a shared in-process fake Redis and uses fast timings.
    """
    server = fakeredis.FakeServer()

    def make_client():
        return fakeredis.FakeAsyncRedis(server=server, decode_responses=True)

    client = make_client()

    async def _get_redis():
        return client

    monkeypatch.setattr(task_queue, "get_redis", _get_redis)
    monkeypatch.setattr(settings, "cv_task_poll_interval_seconds", 0.01)
    monkeypatch.setattr(settings, "cv_task_lease_seconds", 0.3)
    monkeypatch.setattr(settings, "cv_task_retry_base_seconds", 0.01)
    monkeypatch.setattr(settings, "cv_task_retry_max_seconds", 0.05)
    monkeypatch.setattr(settings, "cv_task_max_attempts", 3)
    monkeypatch.setattr(settings, "cv_worker_shutdown_grace_seconds", 0.2)
    return make_client


async def _enqueue(count: int, owner: str = "owner-a", prefix: str = "t") -> list[str]:
    return [
        await task_queue.enqueue_cv_processing(
            cv_text=f"cv {index}",
            file_name=f"cv-{index}.txt",
            task_id=f"{prefix}-{index}",
            created_by_user_id=owner,
            upload_stored=True,
        )
        for index in range(count)
    ]


async def _states(client, task_ids: list[str]) -> dict[str, dict]:
    values = await client.mget(*[f"{task_queue.TASK_RESULT_PREFIX}{task_id}" for task_id in task_ids])
    return {task_id: json.loads(value) for task_id, value in zip(task_ids, values) if value}


async def _run_until(workers: list[CVWorker], done, timeout: float = 15.0) -> None:
    """
    Runs workers until done() is true, then stops them gracefully.
    """
    stop = asyncio.Event()
    runs = [asyncio.create_task(worker.run(stop)) for worker in workers]
    deadline = time.monotonic() + timeout
    try:
        while not await done():
            assert time.monotonic() < deadline, "timed out waiting for the queue"
            for run in runs:
                if run.done():
                    run.result()  # surface a crashed worker
            await asyncio.sleep(0.02)
    finally:
        stop.set()
        await asyncio.wait_for(asyncio.gather(*runs), timeout=5)


def _all_settled(client, task_ids: list[str], statuses=(COMPLETED, FAILED)):
    async def done() -> bool:
        states = await _states(client, task_ids)
        return len(states) == len(task_ids) and all(state["status"] in statuses for state in states.values())
    return done


@pytest.mark.asyncio
async def test_concurrency_limit_is_reached_but_never_exceeded(fake_redis) -> None:
    client = fake_redis()
    task_ids = await _enqueue(12)
    running = 0
    peak = 0

    async def process(**kwargs):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.05)
        running -= 1
        return {"candidate_id": kwargs["task_id"]}

    worker = CVWorker(RedisBroker(client), process, concurrency=3)
    await _run_until([worker], _all_settled(client, task_ids))

    assert peak == 3
    states = await _states(client, task_ids)
    assert {state["status"] for state in states.values()} == {COMPLETED}


@pytest.mark.asyncio
async def test_each_task_is_processed_once_by_competing_workers(fake_redis) -> None:
    task_ids = await _enqueue(30)
    seen: list[str] = []

    async def process(**kwargs):
        seen.append(kwargs["task_id"])
        await asyncio.sleep(0.005)
        return {}

    # Separate clients on one server, like separate worker processes.
    workers = [CVWorker(RedisBroker(fake_redis()), process, concurrency=4) for _ in range(3)]
    await _run_until(workers, _all_settled(fake_redis(), task_ids))

    assert sorted(seen) == sorted(task_ids)
    assert len(seen) == len(set(seen))
    client = fake_redis()
    assert await client.llen(TASK_QUEUE_KEY) == 0
    assert await client.llen(PROCESSING_KEY) == 0


@pytest.mark.asyncio
async def test_task_of_a_crashed_worker_is_recovered(fake_redis) -> None:
    client = fake_redis()
    [task_id] = await _enqueue(1)

    # A worker claims the task and dies: no heartbeat, no ack.
    crashed = await RedisBroker(fake_redis()).claim("crashed-worker")
    assert crashed is not None and crashed.task_id == task_id
    assert await client.llen(PROCESSING_KEY) == 1

    processed: list[str] = []

    async def process(**kwargs):
        processed.append(kwargs["task_id"])
        return {}

    survivor = CVWorker(RedisBroker(client), process, concurrency=1)
    await _run_until([survivor], _all_settled(client, [task_id]))

    state = (await _states(client, [task_id]))[task_id]
    assert processed == [task_id]
    assert state["status"] == COMPLETED
    assert state["attempts"] == 1  # the abandoned run counts as an attempt


@pytest.mark.asyncio
async def test_transient_errors_are_retried_with_backoff(fake_redis) -> None:
    client = fake_redis()
    [task_id] = await _enqueue(1)
    calls = 0

    async def process(**kwargs):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ConnectionError("database connection reset")
        return {"candidate_id": "c1"}

    worker = CVWorker(RedisBroker(client), process, concurrency=1)
    await _run_until([worker], _all_settled(client, [task_id]))

    state = (await _states(client, [task_id]))[task_id]
    assert calls == 3
    assert state["status"] == COMPLETED
    assert state["attempts"] == 2
    assert await client.llen(DEAD_LETTER_KEY) == 0


@pytest.mark.asyncio
async def test_permanent_errors_fail_at_once_without_leaking_details(fake_redis) -> None:
    client = fake_redis()
    task_ids = await _enqueue(2)
    calls: dict[str, int] = {}
    cleaned: list[str] = []

    async def process(**kwargs):
        calls[kwargs["task_id"]] = calls.get(kwargs["task_id"], 0) + 1
        if kwargs["task_id"] == task_ids[0]:
            raise KeyError("internal column secret_token_value")
        raise PermanentTaskError("The CV does not contain enough readable text.")

    async def cleanup(task):
        cleaned.append(task["task_id"])

    worker = CVWorker(RedisBroker(client), process, cleanup_func=cleanup, concurrency=2)
    await _run_until([worker], _all_settled(client, task_ids))

    states = await _states(client, task_ids)
    assert calls == {task_ids[0]: 1, task_ids[1]: 1}  # no retries
    unexpected, validation = states[task_ids[0]], states[task_ids[1]]
    assert unexpected["status"] == FAILED and unexpected["error_code"] == "processing_failed"
    assert "secret" not in json.dumps(unexpected)
    assert validation["status"] == FAILED and validation["error"] == "The CV does not contain enough readable text."
    assert sorted(cleaned) == sorted(task_ids)
    assert await client.llen(DEAD_LETTER_KEY) == 2


@pytest.mark.asyncio
async def test_exhausted_transient_retries_end_in_dead_letter(fake_redis) -> None:
    client = fake_redis()
    [task_id] = await _enqueue(1)
    calls = 0

    async def process(**kwargs):
        nonlocal calls
        calls += 1
        raise TimeoutError("ollama timed out")

    worker = CVWorker(RedisBroker(client), process, concurrency=1)
    await _run_until([worker], _all_settled(client, [task_id]))

    state = (await _states(client, [task_id]))[task_id]
    assert calls == settings.cv_task_max_attempts
    assert state["status"] == FAILED and state["attempts"] == settings.cv_task_max_attempts
    dead = json.loads((await client.lrange(DEAD_LETTER_KEY, 0, -1))[0])
    assert dead["task_id"] == task_id


@pytest.mark.asyncio
async def test_states_move_from_queued_to_processing_to_completed(fake_redis) -> None:
    client = fake_redis()
    [task_id] = await _enqueue(1)
    assert (await task_queue.get_task_result(task_id, "owner-a"))["status"] == QUEUED
    release = asyncio.Event()
    observed: list[str] = []

    async def process(**kwargs):
        observed.append((await task_queue.get_task_result(task_id, "owner-a"))["status"])
        await release.wait()
        return {"candidate_id": "c1", "full_name": "Jane"}

    worker = CVWorker(RedisBroker(client), process, concurrency=1)

    async def done() -> bool:
        if observed:
            release.set()
        return await _all_settled(client, [task_id])()

    await _run_until([worker], done)
    final = await task_queue.get_task_result(task_id, "owner-a")
    assert observed == ["processing"]
    assert final["status"] == COMPLETED and final["full_name"] == "Jane"


@pytest.mark.asyncio
async def test_task_results_are_only_visible_to_their_owner(fake_redis) -> None:
    [task_id] = await _enqueue(1, owner="owner-a")

    assert (await task_queue.get_task_result(task_id, "owner-a"))["status"] == QUEUED
    assert await task_queue.get_task_result(task_id, "owner-b") is None
    assert (await task_queue.get_task_results([task_id], "owner-b"))[task_id] == {
        "task_id": task_id,
        "status": "pending",
    }


@pytest.mark.asyncio
async def test_shutdown_requeues_running_tasks_and_awaits_consumers(fake_redis) -> None:
    client = fake_redis()
    task_ids = await _enqueue(3)
    started = asyncio.Event()

    async def process(**kwargs):
        started.set()
        await asyncio.sleep(60)  # longer than the shutdown grace period
        return {}

    worker = CVWorker(RedisBroker(client), process, concurrency=2)
    stop = asyncio.Event()
    run = asyncio.create_task(worker.run(stop))
    await asyncio.wait_for(started.wait(), 5)
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(run, timeout=5)

    assert worker.running == set()
    assert await client.llen(PROCESSING_KEY) == 0
    assert sorted(json.loads(raw)["task_id"] for raw in await client.lrange(TASK_QUEUE_KEY, 0, -1)) == sorted(task_ids)
    states = await _states(client, task_ids)
    assert {state["status"] for state in states.values()} == {QUEUED}


@pytest.mark.asyncio
async def test_in_memory_broker_follows_the_same_rules(monkeypatch) -> None:
    async def no_redis():
        return None

    monkeypatch.setattr(task_queue, "get_redis", no_redis)
    monkeypatch.setattr(settings, "cv_task_poll_interval_seconds", 0.01)
    monkeypatch.setattr(settings, "cv_task_lease_seconds", 0.3)
    monkeypatch.setattr(settings, "cv_task_retry_base_seconds", 0.01)
    for store in (task_queue._in_memory_tasks, task_queue._in_memory_results, task_queue._in_memory_task_owners, task_queue._in_memory_delayed):
        store.clear()
    task_ids = await _enqueue(4, prefix="mem")
    failures = {"mem-0": 1}

    async def process(**kwargs):
        if failures.get(kwargs["task_id"], 0):
            failures[kwargs["task_id"]] -= 1
            raise ConnectionError("blip")
        return {}

    worker = CVWorker(task_queue._memory_broker, process, concurrency=2)

    async def done() -> bool:
        states = [task_queue._in_memory_results.get(task_id, {}).get("status") for task_id in task_ids]
        return all(status == COMPLETED for status in states)

    await _run_until([worker], done)
    assert task_queue._in_memory_results["mem-0"]["attempts"] == 1


def test_error_classification() -> None:
    from sqlalchemy.exc import IntegrityError, OperationalError

    assert is_transient_error(ConnectionError())
    assert is_transient_error(asyncio.TimeoutError())
    assert is_transient_error(OperationalError("SELECT 1", {}, Exception("database is locked")))
    assert not is_transient_error(IntegrityError("INSERT", {}, Exception("unique")))
    assert not is_transient_error(ValueError("bad pdf"))
    assert not is_transient_error(FileNotFoundError("gone"))
    assert not is_transient_error(PermanentTaskError("bad"))
