"""
Database storage for queued CV uploads.

The API stores each queued file here before enqueueing its task, so any worker that
shares the database can read it, on any machine; Redis only carries the task id.
Rows are deleted when their task completes or fails for good, and a periodic purge
removes orphans (an upload whose enqueue failed, or a task lost with Redis data).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.cv_upload import CVUpload

logger = logging.getLogger(__name__)


@dataclass
class PendingUpload:
    task_id: str
    file_name: str
    content: bytes
    created_by_user_id: str | None


async def store_uploads(session: AsyncSession, uploads: list[PendingUpload]) -> None:
    """
    Saves queued uploads and commits, so they exist before their tasks are enqueued.
    """
    for upload in uploads:
        session.add(CVUpload(
            task_id=upload.task_id,
            created_by_user_id=upload.created_by_user_id,
            file_name=upload.file_name,
            content=upload.content,
        ))
    await session.commit()


async def load_upload(session: AsyncSession, task_id: str) -> CVUpload | None:
    """
    Returns the stored upload for a task, if it still exists.
    """
    result = await session.execute(select(CVUpload).where(CVUpload.task_id == task_id))
    return result.scalar_one_or_none()


async def delete_uploads(session: AsyncSession, task_ids: list[str]) -> None:
    """
    Deletes stored uploads and commits.
    """
    if task_ids:
        await session.execute(delete(CVUpload).where(CVUpload.task_id.in_(task_ids)))
        await session.commit()


async def purge_stale_uploads(session: AsyncSession, older_than_hours: float | None = None) -> int:
    """
    Deletes uploads older than the retention window; returns how many were removed.
    """
    hours = settings.cv_upload_retention_hours if older_than_hours is None else older_than_hours
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    result = await session.execute(delete(CVUpload).where(CVUpload.created_at < cutoff))
    await session.commit()
    removed = result.rowcount or 0
    if removed:
        logger.info("Purged %d stale queued CV uploads", removed)
    return removed
