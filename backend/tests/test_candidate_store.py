"""
Candidate upsert under concurrency: one row per owner + email, idempotent task
redelivery, per-owner isolation, and the email_key backfill for legacy rows.
"""
import asyncio
import uuid

import pytest
from sqlalchemy import func, select, text

from app.core import db
from app.core.db import backfill_candidate_email_keys, init_db
from app.models.candidate import Candidate, candidate_email_key
from app.models.user import User
from app.services import candidate_store
from app.services.candidate_store import candidate_id_for_task, upsert_candidate
from app.services.cv_parser import parse_cv_text


async def _owner() -> str:
    await init_db()
    owner_id = str(uuid.uuid4())
    async with db.SessionLocal() as session:
        session.add(User(
            id=owner_id,
            email=f"owner-{owner_id[:8]}@example.com",
            password_hash="x",
            full_name="Owner",
            role="owner",
        ))
        await session.commit()
    return owner_id


def _profile(email: str | None, name: str = "Jane Candidate", skills: str = "Python, FastAPI"):
    contact = f"{email}\n" if email else ""
    return parse_cv_text(f"{name}\n{contact}Skills\n{skills}\nExperience\nBuilt APIs with Python for three years.")


async def _count(owner_id: str, email: str | None = None) -> int:
    async with db.SessionLocal() as session:
        stmt = select(func.count()).select_from(Candidate).where(Candidate.created_by_user_id == owner_id)
        if email is not None:
            stmt = stmt.where(func.lower(Candidate.email) == email.lower())
        return (await session.execute(stmt)).scalar_one()


async def _upsert(profile, owner_id, **kwargs):
    async with db.SessionLocal() as session:
        return await upsert_candidate(session, profile=profile, owner_id=owner_id, **kwargs)


@pytest.mark.asyncio
async def test_simultaneous_uploads_of_one_email_create_one_candidate(monkeypatch) -> None:
    owner_id = await _owner()
    email = f"race-{uuid.uuid4().hex[:6]}@example.com"

    # Hold both lookups until both have run, so both tasks try to insert.
    real_find = candidate_store._find_by_email_key
    arrived = 0
    both_looked = asyncio.Event()

    async def racing_find(session, key):
        nonlocal arrived
        result = await real_find(session, key)
        arrived += 1
        if arrived >= 2:
            both_looked.set()
        if arrived <= 2:
            await asyncio.wait_for(both_looked.wait(), 5)
        return result

    monkeypatch.setattr(candidate_store, "_find_by_email_key", racing_find)
    first, second = await asyncio.gather(
        _upsert(_profile(email, skills="Python"), owner_id),
        _upsert(_profile(email.upper(), skills="Python, Docker"), owner_id),
    )

    assert first.candidate.id == second.candidate.id
    assert sorted([first.created, second.created]) == [False, True]
    assert await _count(owner_id, email) == 1


@pytest.mark.asyncio
async def test_reupload_updates_the_existing_candidate() -> None:
    owner_id = await _owner()
    email = f"again-{uuid.uuid4().hex[:6]}@example.com"

    created = await _upsert(_profile(email, skills="Python"), owner_id, file_name="a.txt", content=b"one")
    updated = await _upsert(_profile(email, skills="Python, Kubernetes"), owner_id, file_name="b.txt", content=b"two")

    assert created.created and not updated.created
    assert updated.candidate.id == created.candidate.id
    assert "kubernetes" in updated.candidate.skills
    assert updated.candidate.cv_file_name == "b.txt"
    assert await _count(owner_id, email) == 1


@pytest.mark.asyncio
async def test_same_email_for_different_owners_stays_separate() -> None:
    owner_a, owner_b = await _owner(), await _owner()
    email = f"shared-{uuid.uuid4().hex[:6]}@example.com"

    a = await _upsert(_profile(email), owner_a)
    b = await _upsert(_profile(email), owner_b)

    assert a.created and b.created
    assert a.candidate.id != b.candidate.id
    assert a.candidate.email_key != b.candidate.email_key


@pytest.mark.asyncio
async def test_cvs_without_email_are_not_merged_but_redelivery_is_idempotent() -> None:
    owner_id = await _owner()
    task_id = str(uuid.uuid4())

    first = await _upsert(_profile(None, name="No Mail One"), owner_id)
    second = await _upsert(_profile(None, name="No Mail One"), owner_id)
    assert first.candidate.id != second.candidate.id  # nothing identifies them as one person
    assert first.candidate.email_key is None

    delivered = await _upsert(_profile(None, name="Queued"), owner_id, candidate_id=candidate_id_for_task(task_id))
    redelivered = await _upsert(_profile(None, name="Queued"), owner_id, candidate_id=candidate_id_for_task(task_id))
    assert delivered.created and not redelivered.created
    assert redelivered.candidate.id == delivered.candidate.id


@pytest.mark.asyncio
async def test_backfill_keeps_legacy_duplicates_and_keys_the_lowest_id() -> None:
    owner_id = await _owner()
    email = f"Legacy-{uuid.uuid4().hex[:6]}@Example.com"
    ids = sorted(str(uuid.uuid4()) for _ in range(2))
    async with db.SessionLocal() as session:
        for candidate_id in reversed(ids):
            session.add(Candidate(
                id=candidate_id, created_by_user_id=owner_id, email=email, email_key=None,
                skills=[], experience=[], education=[], projects=[], raw_text="legacy",
            ))
        await session.commit()

    async with db.engine.begin() as connection:
        await backfill_candidate_email_keys(connection)

    async with db.SessionLocal() as session:
        rows = {
            row.id: row.email_key
            for row in (await session.execute(select(Candidate).where(Candidate.id.in_(ids)))).scalars()
        }
    assert rows == {ids[0]: candidate_email_key(owner_id, email), ids[1]: None}

    # Uploads keep updating the row that already held that email.
    result = await _upsert(_profile(email.lower()), owner_id)
    assert result.candidate.id == ids[0] and not result.created


@pytest.mark.asyncio
async def test_email_key_is_unique_in_the_database() -> None:
    await init_db()
    async with db.engine.connect() as connection:
        if connection.dialect.name == "sqlite":
            indexes = (await connection.execute(text("PRAGMA index_list(candidates)"))).fetchall()
            unique = {row[1] for row in indexes if row[2]}
            assert "ix_candidates_email_key" in unique
