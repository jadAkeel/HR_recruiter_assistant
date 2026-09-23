"""
Bulk upload end to end through the API and the in-process worker, plus upload
storage cleanup: queued files live in the database until their task settles.
"""
import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core import db
from app.core.config import settings
from app.core.db import init_db
from app.main import create_app
from app.models.candidate import Candidate
from app.models.cv_upload import CVUpload
from app.models.user import User
from app.services import task_queue
from app.services.auth import hash_password
from app.services.cv_uploads import PendingUpload, purge_stale_uploads, store_uploads


def _reset_memory_queue() -> None:
    for store in (
        task_queue._in_memory_tasks,
        task_queue._in_memory_processing,
        task_queue._in_memory_delayed,
        task_queue._in_memory_results,
        task_queue._in_memory_task_owners,
    ):
        store.clear()
    task_queue._in_memory_dead.clear()


@pytest.fixture
def memory_queue(monkeypatch):
    async def no_redis():
        return None

    monkeypatch.setattr(task_queue, "get_redis", no_redis)
    monkeypatch.setattr(settings, "cv_task_poll_interval_seconds", 0.02)
    monkeypatch.setattr(settings, "cv_task_retry_base_seconds", 0.05)
    monkeypatch.setattr(settings, "cv_task_lease_seconds", 1.5)
    _reset_memory_queue()
    yield
    _reset_memory_queue()


async def _seed_user() -> tuple[str, str, str]:
    await init_db()
    email = f"flow-{uuid.uuid4().hex[:8]}@example.com"
    user_id = str(uuid.uuid4())
    async with db.SessionLocal() as session:
        session.add(User(id=user_id, email=email, password_hash=hash_password("password123"), full_name="Flow", role="owner"))
        await session.commit()
    return user_id, email, "password123"


async def _db_counts(owner_id: str, email: str, task_ids: list[str]) -> tuple[int, int, int]:
    async with db.SessionLocal() as session:
        same_email = (await session.execute(
            select(func.count()).select_from(Candidate).where(
                Candidate.created_by_user_id == owner_id, func.lower(Candidate.email) == email.lower()
            )
        )).scalar_one()
        total = (await session.execute(
            select(func.count()).select_from(Candidate).where(Candidate.created_by_user_id == owner_id)
        )).scalar_one()
        uploads = (await session.execute(
            select(func.count()).select_from(CVUpload).where(CVUpload.task_id.in_(task_ids))
        )).scalar_one()
    return same_email, total, uploads


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    token = client.post("/api/v1/auth/login", json={"email": email, "password": password}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_bulk_upload_is_processed_concurrently_without_duplicates(memory_queue, monkeypatch) -> None:
    monkeypatch.setattr(settings, "cv_worker_concurrency", 3)
    owner_id, owner_email, password = asyncio.run(_seed_user())
    _, other_email, other_password = asyncio.run(_seed_user())
    shared = f"dup-{uuid.uuid4().hex[:6]}@example.com"

    def cv(name: str, email: str, skills: str) -> bytes:
        return f"{name}\n{email}\nSkills\n{skills}\nExperience\nBuilt services for three years.".encode()

    files = [
        ("files", ("a.txt", cv("Dana Dup", shared, "Python, FastAPI"), "text/plain")),
        ("files", ("b.txt", cv("Dana Dup", shared.upper(), "Python, Docker"), "text/plain")),
        ("files", ("c.txt", cv("Omar Other", f"omar-{uuid.uuid4().hex[:6]}@example.com", "Java"), "text/plain")),
        ("files", ("virus.exe", b"MZ", "application/octet-stream")),
    ]
    with TestClient(create_app()) as client:
        headers = _login(client, owner_email, password)
        response = client.post("/api/v1/candidates/async/bulk", params={"use_llm": "false"}, files=files, headers=headers)
        assert response.status_code == 200, response.text
        tasks = response.json()["tasks"]
        assert [task["status"] for task in tasks] == ["queued", "queued", "queued", "failed"]
        assert [task["filename"] for task in tasks] == ["a.txt", "b.txt", "c.txt", "virus.exe"]
        task_ids = [task["task_id"] for task in tasks if "task_id" in task]
        assert len(set(task_ids)) == 3

        deadline = time.monotonic() + 30
        while True:
            states = client.post("/api/v1/candidates/async/bulk/status", json={"task_ids": task_ids}, headers=headers).json()
            if all(state["status"] in ("completed", "failed") for state in states.values()):
                break
            assert time.monotonic() < deadline, states
            time.sleep(0.1)
        assert {state["status"] for state in states.values()} == {"completed"}, states

        other = _login(client, other_email, other_password)
        hidden = client.post("/api/v1/candidates/async/bulk/status", json={"task_ids": task_ids}, headers=other).json()
        assert {state["status"] for state in hidden.values()} == {"pending"}
        assert client.get(f"/api/v1/candidates/async/{task_ids[0]}", headers=other).json() == {
            "task_id": task_ids[0], "status": "pending",
        }

    same_email, total, uploads = asyncio.run(_db_counts(owner_id, shared, task_ids))
    assert same_email == 1  # two concurrent tasks, one candidate
    assert total == 2
    assert uploads == 0  # stored uploads are removed once processed


def test_failed_task_removes_its_stored_upload(memory_queue) -> None:
    from app.services.cv_ingest import discard_queued_upload, process_queued_cv
    from app.services.task_queue import CVWorker

    owner_id, _, _ = asyncio.run(_seed_user())
    task_id = str(uuid.uuid4())

    async def scenario() -> dict:
        async with db.SessionLocal() as session:
            await store_uploads(session, [PendingUpload(task_id, "broken.pdf", b"%PDF-1.4 not really a pdf", owner_id)])
        await task_queue.enqueue_cv_processing(None, "broken.pdf", task_id=task_id, created_by_user_id=owner_id, upload_stored=True)
        worker = CVWorker(task_queue._memory_broker, process_queued_cv, cleanup_func=discard_queued_upload, concurrency=1)
        stop = asyncio.Event()
        run = asyncio.create_task(worker.run(stop))
        deadline = time.monotonic() + 20
        while task_queue._in_memory_results.get(task_id, {}).get("status") not in ("completed", "failed"):
            assert time.monotonic() < deadline
            await asyncio.sleep(0.05)
        stop.set()
        await run
        async with db.SessionLocal() as session:
            assert await session.get(CVUpload, task_id) is None
        return task_queue._in_memory_results[task_id]

    state = asyncio.run(scenario())
    assert state["status"] == "failed"
    assert state["attempts"] == 1  # permanent: not retried
    assert state["error"] == "The CV file could not be read. Upload a PDF, DOCX or TXT file with selectable text."


def test_enqueue_failure_deletes_the_upload_and_hides_details(monkeypatch) -> None:
    from app.api import candidates as candidates_api

    _, email, password = asyncio.run(_seed_user())

    async def broken_enqueue(**kwargs):
        raise RuntimeError("redis://internal-host:6379 refused")

    monkeypatch.setattr(candidates_api, "enqueue_cv_processing", broken_enqueue)
    with TestClient(create_app()) as client:
        headers = _login(client, email, password)
        bulk = client.post(
            "/api/v1/candidates/async/bulk",
            files=[("files", ("a.txt", b"Name\nname@example.com\nSkills\nPython, SQL", "text/plain"))],
            headers=headers,
        ).json()
        single = client.post(
            "/api/v1/candidates/async",
            files={"file": ("b.txt", b"Name\nname@example.com\nSkills\nPython, SQL", "text/plain")},
            headers=headers,
        )

    assert bulk["tasks"][0]["status"] == "failed"
    assert bulk["tasks"][0]["error"] == candidates_api.QUEUE_UNAVAILABLE_MESSAGE
    assert single.status_code == 503 and "internal-host" not in single.text

    async def remaining() -> int:
        async with db.SessionLocal() as session:
            return (await session.execute(select(func.count()).select_from(CVUpload).where(CVUpload.file_name.in_(["a.txt", "b.txt"])))).scalar_one()

    assert asyncio.run(remaining()) == 0


def test_purge_removes_only_stale_uploads() -> None:
    fresh, stale = str(uuid.uuid4()), str(uuid.uuid4())

    async def scenario() -> tuple[bool, bool]:
        await init_db()
        async with db.SessionLocal() as session:
            await store_uploads(session, [PendingUpload(fresh, "f.txt", b"x", None), PendingUpload(stale, "s.txt", b"x", None)])
            row = await session.get(CVUpload, stale)
            row.created_at = datetime.now(timezone.utc) - timedelta(hours=settings.cv_upload_retention_hours + 1)
            await session.commit()
            await purge_stale_uploads(session)
        async with db.SessionLocal() as session:
            return await session.get(CVUpload, fresh) is not None, await session.get(CVUpload, stale) is not None

    assert asyncio.run(scenario()) == (True, False)
