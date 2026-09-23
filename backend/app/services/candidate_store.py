"""
Creates or updates a candidate from a parsed CV, safely under concurrency.

Shared by the synchronous upload endpoint and the queue worker. A candidate is
identified by its owner plus normalized email (Candidate.email_key, unique), so two
concurrent uploads of the same CV by one owner update one row: the loser of the
insert race gets an IntegrityError and updates the winner's row instead. A CV with
no email has no dedupe key; each upload creates its own candidate, except that a
queued task always derives the same candidate id (candidate_id_for_task), so a task
redelivered after a worker crash updates the row it already created.
"""
from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.candidate import Candidate, candidate_email_key

logger = logging.getLogger(__name__)

_TASK_CANDIDATE_NAMESPACE = uuid.UUID("5b0f3c2e-8a7d-4f61-9c3e-2d1a6b9e4f70")
CV_FILE_EXTENSIONS = (".pdf", ".docx", ".txt")


def candidate_id_for_task(task_id: str) -> str:
    """
    Returns the candidate id a queued task creates, stable across redeliveries.
    """
    return str(uuid.uuid5(_TASK_CANDIDATE_NAMESPACE, task_id))


def _dump_items(items: Any) -> list[Any] | None:
    """
    Serializes parsed profile entries (pydantic models or dicts) for JSON columns.
    """
    dumped = [item.model_dump() if hasattr(item, "model_dump") else item for item in items or []]
    return dumped or None


def apply_profile(candidate: Candidate, profile: Any) -> None:
    """
    Copies parsed profile fields onto a candidate and refreshes its dedupe key.
    """
    candidate.full_name = profile.full_name
    candidate.email = profile.email
    candidate.email_key = candidate_email_key(candidate.created_by_user_id, profile.email)
    candidate.phone = profile.phone
    candidate.skills = profile.skills
    candidate.skills_detailed = _dump_items(profile.skills_detailed)
    candidate.experience = profile.experience
    candidate.experience_entries = _dump_items(profile.experience_entries)
    candidate.education = profile.education
    candidate.education_entries = _dump_items(profile.education_entries)
    candidate.projects = profile.projects
    candidate.negative_skills = profile.negative_skills or None
    candidate.learning_skills = profile.learning_skills or None
    candidate.uncatalogued_skills = profile.uncatalogued_skills or None
    candidate.total_years_experience = profile.total_years_experience
    candidate.raw_text = profile.raw_text


@dataclass
class UpsertResult:
    candidate: Candidate
    created: bool


async def _find_by_email_key(session: AsyncSession, key: str) -> Candidate | None:
    """
    Loads the candidate holding a dedupe key, row-locked on PostgreSQL until commit.
    """
    result = await session.execute(
        select(Candidate).where(Candidate.email_key == key).with_for_update()
    )
    return result.scalars().first()


async def _find_task_candidate(session: AsyncSession, candidate_id: str, owner_id: str | None) -> Candidate | None:
    """
    Loads the candidate a redelivered task created earlier, if it belongs to the owner.
    """
    candidate = await session.get(Candidate, candidate_id)
    if candidate is not None and candidate.created_by_user_id != owner_id:
        raise RuntimeError("Task candidate id belongs to another owner")
    return candidate


async def _update(session: AsyncSession, candidate: Candidate, profile: Any, file_name: str | None, content: bytes | None) -> None:
    """
    Overwrites a candidate with a newer CV and commits.
    """
    apply_profile(candidate, profile)
    if content is not None:
        candidate.cv_file_name = file_name
        candidate.cv_content = content
    await session.commit()


async def upsert_candidate(
    session: AsyncSession,
    *,
    profile: Any,
    owner_id: str | None,
    file_name: str | None = None,
    content: bytes | None = None,
    candidate_id: str | None = None,
) -> UpsertResult:
    """
    Creates the candidate for a parsed CV, or updates the owner's existing candidate
    with the same email. Pass candidate_id (from candidate_id_for_task) for queued
    uploads so a redelivered task is idempotent even without an email.
    """
    key = candidate_email_key(owner_id, profile.email)
    existing = await _find_by_email_key(session, key) if key else None
    if existing is None and candidate_id:
        existing = await _find_task_candidate(session, candidate_id, owner_id)
    if existing is not None:
        await _update(session, existing, profile, file_name, content)
        return UpsertResult(existing, created=False)

    new_id = candidate_id or str(uuid.uuid4())
    candidate = Candidate(
        id=new_id,
        created_by_user_id=owner_id,
        cv_file_name=file_name if content is not None else None,
        cv_content=content,
    )
    apply_profile(candidate, profile)
    session.add(candidate)
    try:
        await session.commit()
        return UpsertResult(candidate, created=True)
    except IntegrityError:
        # Another task inserted the same owner/email (or this task's id) first.
        await session.rollback()

    existing = await _find_by_email_key(session, key) if key else None
    if existing is None:
        existing = await _find_task_candidate(session, new_id, owner_id)
    if existing is None:
        raise RuntimeError("Candidate insert conflicted but no conflicting row was found")
    logger.info("Concurrent upload resolved to existing candidate", extra={"candidate_id": existing.id})
    await _update(session, existing, profile, file_name, content)
    return UpsertResult(existing, created=False)


# ---------------------------------------------------------------------------
# Disk copy of the CV. The database copy (cv_content) is what downloads serve;
# this is a fallback for rows without it, written atomically off the event loop.
# ---------------------------------------------------------------------------

def cv_storage_dir() -> Path:
    """
    Returns the configured directory for stored CV files.
    """
    return Path(settings.cv_storage_path)


def _write_cv_file_sync(candidate_id: str, file_name: str, content: bytes) -> None:
    """
    Replaces a candidate's stored CV file; a temp file plus rename keeps concurrent
    writers from leaving a half-written file.
    """
    storage = cv_storage_dir()
    storage.mkdir(parents=True, exist_ok=True)
    ext = Path(file_name).suffix.lower()
    if ext not in CV_FILE_EXTENSIONS:
        ext = ".pdf"
    for other in CV_FILE_EXTENSIONS:
        if other != ext:
            (storage / f"{candidate_id}{other}").unlink(missing_ok=True)
    dest = storage / f"{candidate_id}{ext}"
    tmp = storage / f".{candidate_id}.{uuid.uuid4().hex}.tmp"
    tmp.write_bytes(content)
    os.replace(tmp, dest)


async def write_cv_file(candidate_id: str, file_name: str, content: bytes) -> str:
    """
    Stores the CV file for a candidate and returns its API URL.
    """
    await asyncio.to_thread(_write_cv_file_sync, candidate_id, file_name, content)
    return f"/api/v1/candidates/{candidate_id}/cv"
