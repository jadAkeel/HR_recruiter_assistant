from __future__ import annotations

from sqlalchemy import JSON, Float, ForeignKey, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def candidate_email_key(owner_id: str | None, email: str | None) -> str | None:
    """
    Builds the per-owner dedupe key for a candidate email; None when there is no email.
    """
    normalized = str(email or "").strip().lower()
    if not normalized:
        return None
    return f"{owner_id or '-'}:{normalized}"[:255]


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=True, index=True
    )
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    # "<owner id or ->:<lowercased email>", unique so concurrent uploads of the same
    # CV by one owner update one row. NULL when the CV has no email (no dedupe key),
    # and for legacy duplicate rows kept by migration 0009.
    email_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    skills: Mapped[list[str]] = mapped_column(JSON)
    skills_detailed: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    experience: Mapped[list[str]] = mapped_column(JSON)
    experience_entries: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    education: Mapped[list[str]] = mapped_column(JSON)
    education_entries: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    projects: Mapped[list[str]] = mapped_column(JSON)
    negative_skills: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    learning_skills: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    uncatalogued_skills: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    total_years_experience: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_text: Mapped[str] = mapped_column(Text)
    cv_file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cv_content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
