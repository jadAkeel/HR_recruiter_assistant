import asyncio
import uuid
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.db import SessionLocal, init_db
from app.models.candidate import Candidate


def _assert_off_event_loop() -> None:
    """
    Fails when called on a thread that is running an asyncio event loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AssertionError("CPU-bound CV work ran on the event loop thread")


@pytest.mark.asyncio
async def test_worker_processes_a_pending_cv_off_the_event_loop(monkeypatch, tmp_path) -> None:
    """
    Checks that the queue worker reads a task queued before uploads moved to the
    database (a file path on disk), parses it in a worker thread, stores the
    candidate, and removes the file.
    """
    import app.main as main_module
    from app.services import cv_parser, task_queue

    captured: dict = {}

    async def _capture_worker(process_func, refine_func=None, **kwargs):
        captured["process"] = process_func

    monkeypatch.setattr(task_queue, "run_cv_worker", _capture_worker)
    monkeypatch.setattr(settings, "cv_storage_path", str(tmp_path / "cvs"))

    real_extract, real_parse = cv_parser.extract_text, cv_parser.parse_cv_text

    def _extract(file_name, content):
        _assert_off_event_loop()
        return real_extract(file_name, content)

    def _parse(text):
        _assert_off_event_loop()
        return real_parse(text)

    monkeypatch.setattr(cv_parser, "extract_text", _extract)
    monkeypatch.setattr(cv_parser, "parse_cv_text", _parse)

    await init_db()
    await main_module._cv_worker()

    email = f"worker-{uuid.uuid4().hex[:8]}@example.com"
    pending = tmp_path / "cvs" / "pending" / f"{uuid.uuid4()}.txt"
    pending.parent.mkdir(parents=True)
    pending.write_bytes(f"Worker Candidate\n{email}\nSkills\nPython, FastAPI".encode())

    result = await captured["process"](
        cv_text=None,
        file_name="worker.txt",
        use_llm=False,
        file_path=str(pending),
    )

    assert result["status"] == "created"
    assert not pending.exists()
    assert Path(settings.cv_storage_path, f"{result['candidate_id']}.txt").exists()
    async with SessionLocal() as session:
        candidate = await session.get(Candidate, result["candidate_id"])
    assert candidate is not None and candidate.email == email
    assert "python" in candidate.skills


@pytest.mark.asyncio
async def test_rule_based_enhanced_parse_runs_off_the_event_loop(monkeypatch) -> None:
    """
    Checks that parse_async keeps sentence parsing and rule matching in threads.
    """
    from app.services.enhanced_cv_parser import get_simple_cv_parser

    parser = get_simple_cv_parser()
    real_nlp, real_rules = parser._parse_text_for_nlp, parser._extract_skills_rule_based

    def _nlp(text):
        _assert_off_event_loop()
        return real_nlp(text)

    def _rules(*args):
        _assert_off_event_loop()
        return real_rules(*args)

    monkeypatch.setattr(parser, "_parse_text_for_nlp", _nlp)
    monkeypatch.setattr(parser, "_extract_skills_rule_based", _rules)

    profile = await parser.parse_async("Thread Candidate\nthread@example.com\nSkills\nPython, Docker")

    assert "python" in profile.skills


@pytest.mark.asyncio
async def test_optional_embedding_failure_does_not_fail_a_saved_cv(monkeypatch, tmp_path) -> None:
    from app.models.embedding import Embedding
    from app.services import candidate_text
    from app.services.cv_ingest import process_queued_cv

    await init_db()
    monkeypatch.setattr(settings, "cv_storage_path", str(tmp_path))
    email = f"embedding-failure-{uuid.uuid4().hex[:8]}@example.com"

    async def conflicting_embedding(session, candidate_id, profile):
        # Put the session in the same failed-transaction state as a real unique
        # constraint failure, rather than raising a plain mocked exception.
        for _ in range(2):
            session.add(Embedding(
                entity_type="candidate", entity_id=candidate_id,
                embedding_json=[0.1] * settings.embedding_dimension, is_fallback=True,
            ))
        await session.flush()

    monkeypatch.setattr(candidate_text, "upsert_candidate_embedding", conflicting_embedding)
    result = await process_queued_cv(
        f"Saved Candidate\n{email}\nSkills\nPython, FastAPI", "candidate.txt", False,
    )
    assert result["status"] == "created"
    async with SessionLocal() as session:
        candidate = await session.get(Candidate, result["candidate_id"])
        assert candidate.email == email
        assert "python" in candidate.skills
