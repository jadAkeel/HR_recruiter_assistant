from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class CVUpload(Base):
    """
    A queued CV file, kept in the shared database until its task finishes, so a
    worker on another machine can read it without shared disk storage.
    """

    __tablename__ = "cv_uploads"

    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        default=lambda: datetime.now(timezone.utc),
    )
