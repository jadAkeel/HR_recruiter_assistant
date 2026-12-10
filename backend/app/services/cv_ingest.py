"""
Queue worker handlers: turn one queued CV upload into a candidate.

Safe to run concurrently and to repeat: the candidate is upserted by owner + email
(or by the task-derived id when the CV has no email), see candidate_store.
CPU-bound steps (text extraction, rule parsing, file writes) run in threads so
other tasks on the same event loop keep making progress on their I/O.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from app.core import db
from app.services import cv_parser
from app.services.candidate_store import candidate_id_for_task, upsert_candidate, write_cv_file
from app.services.cv_uploads import delete_uploads, load_upload, purge_stale_uploads
from app.services.task_queue import PermanentTaskError

logger = logging.getLogger(__name__)

UNREADABLE_FILE_MESSAGE = "The CV file could not be read. Upload a PDF, DOCX or TXT file with selectable text."
NO_TEXT_MESSAGE = "The CV does not contain enough readable text."
MISSING_UPLOAD_MESSAGE = "The uploaded CV is no longer available. Please upload it again."


def _read_file(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


async def _load_content(task_id: str | None, file_path: str | None) -> tuple[bytes | None, bool]:
    """
    Returns (content, found). Queued uploads live in the database; tasks queued
    before that change still point at a file on the API's disk.
    """
    if task_id:
        async with db.SessionLocal() as session:
            upload = await load_upload(session, task_id)
        if upload is not None:
            return upload.content, True
    if file_path:
        content = await asyncio.to_thread(_read_file, Path(file_path))
        if content is not None:
            return content, True
    return None, False


async def _remove_file(file_path: str | None) -> None:
    if file_path:
        await asyncio.to_thread(Path(file_path).unlink, missing_ok=True)


async def process_queued_cv(
    cv_text: str | None,
    file_name: str,
    use_llm: bool,
    file_path: str | None = None,
    created_by_user_id: str | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    """
    Processes one queued CV upload into a candidate record.
    """
    from app.services.candidate_text import upsert_candidate_embedding
    from app.services.enhanced_cv_parser import get_enhanced_cv_parser
    from app.services.skill_evidence import replace_candidate_skill_evidence
    from app.services.skill_status_refinement import enqueue_if_needed

    content, found = await _load_content(task_id, file_path)
    if content is not None:
        try:
            cv_text = await asyncio.to_thread(cv_parser.extract_text, file_name, content)
        except ValueError as exc:
            raise PermanentTaskError(UNREADABLE_FILE_MESSAGE) from exc
    elif not cv_text and (task_id or file_path):
        raise PermanentTaskError(MISSING_UPLOAD_MESSAGE, code="upload_missing")
    if not cv_text:
        raise PermanentTaskError(NO_TEXT_MESSAGE)

    try:
        if use_llm:
            profile = await get_enhanced_cv_parser().parse_async(cv_text)
        else:
            profile = await asyncio.to_thread(cv_parser.parse_cv_text, cv_text)
    except ValueError as exc:
        raise PermanentTaskError(NO_TEXT_MESSAGE) from exc

    async with db.SessionLocal() as session:
        upsert = await upsert_candidate(
            session,
            profile=profile,
            owner_id=created_by_user_id,
            file_name=file_name,
            content=content,
            candidate_id=candidate_id_for_task(task_id) if task_id else None,
        )
        candidate = upsert.candidate
        candidate_id = candidate.id
        await replace_candidate_skill_evidence(session, candidate, commit=True)
        if content is not None:
            cv_url = await write_cv_file(candidate.id, file_name, content)
        else:
            cv_url = f"/api/v1/candidates/{candidate.id}/cv"
        try:
            await upsert_candidate_embedding(session, candidate_id, profile)
        except Exception:
            await session.rollback()
            logger.warning("Embedding generation failed for candidate %s; candidate data saved", candidate_id, exc_info=True)
            # Rollback expires ORM attributes. Reload the committed profile before
            # upload cleanup and the follow-up skill-status task use it.
            await session.refresh(candidate)
        if task_id:
            await delete_uploads(session, [task_id])
    await _remove_file(file_path)
    await enqueue_if_needed(candidate)

    return {
        "candidate_id": candidate.id,
        "cv_url": cv_url,
        "full_name": profile.full_name,
        "email": profile.email,
        "skills": profile.skills,
        "uncatalogued_skills": profile.uncatalogued_skills,
        "total_years_experience": profile.total_years_experience,
        # The queue stores the task state as "completed"; "outcome" keeps this.
        "status": "created" if upsert.created else "updated",
        "outcome": "created" if upsert.created else "updated",
    }


async def discard_queued_upload(task: dict[str, Any]) -> None:
    """
    Removes a failed task's stored upload (database row and any legacy file).
    """
    async with db.SessionLocal() as session:
        await delete_uploads(session, [task["task_id"]])
    await _remove_file(task.get("file_path"))


async def purge_orphaned_uploads() -> int:
    """
    Deletes stored uploads older than CV_UPLOAD_RETENTION_HOURS.
    """
    async with db.SessionLocal() as session:
        return await purge_stale_uploads(session)


async def refine_skill_status(candidate_id: str, raw_text_hash: str | None = None) -> dict[str, Any]:
    """
    Runs the background LLM pass over one candidate's unresolved skill sentences.
    """
    from app.services.skill_status_refinement import refine_candidate_skill_status

    async with db.SessionLocal() as session:
        return await refine_candidate_skill_status(session, candidate_id, raw_text_hash)
