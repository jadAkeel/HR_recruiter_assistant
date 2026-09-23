"""Deduplicate candidates per owner and email; store queued CV uploads in the database.

Adds candidates.email_key ("<owner id or ->:<lowercased email>") with a unique index,
so concurrent uploads of the same CV by one owner cannot create two candidates, and
the cv_uploads table, so a worker on another machine can read a queued upload.

Existing duplicate candidates keep all their data: only the lowest id per key (the
row uploads already updated) gets the key, the others keep email_key NULL.

Revision ID: 0009_cv_queue_integrity
Revises: 0008_rag_skill_knowledge
Create Date: 2026-09-23
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0009_cv_queue_integrity"
down_revision = "0008_rag_skill_knowledge"
branch_labels = None
depends_on = None

_INDEX = "ix_candidates_email_key"


def _inspector():
    return sa.inspect(op.get_bind())


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = _inspector()
    if not inspector.has_table(table_name):
        return False
    return column_name in {column["name"] for column in inspector.get_columns(table_name)}


def _email_key(owner_id: str | None, email: str | None) -> str | None:
    # Frozen copy of app.models.candidate.candidate_email_key.
    normalized = str(email or "").strip().lower()
    if not normalized:
        return None
    return f"{owner_id or '-'}:{normalized}"[:255]


def _backfill_email_keys() -> None:
    bind = op.get_bind()
    taken = {
        row[0]
        for row in bind.execute(sa.text("SELECT email_key FROM candidates WHERE email_key IS NOT NULL"))
    }
    rows = bind.execute(sa.text(
        "SELECT id, created_by_user_id, email FROM candidates "
        "WHERE email_key IS NULL AND email IS NOT NULL ORDER BY id"
    )).fetchall()
    for candidate_id, owner_id, email in rows:
        key = _email_key(owner_id, email)
        if key is None or key in taken:
            continue
        taken.add(key)
        bind.execute(
            sa.text("UPDATE candidates SET email_key = :key WHERE id = :id"),
            {"key": key, "id": candidate_id},
        )


def upgrade() -> None:
    if _inspector().has_table("candidates"):
        if not _has_column("candidates", "email_key"):
            op.add_column("candidates", sa.Column("email_key", sa.String(length=255), nullable=True))
        _backfill_email_keys()
        indexes = {index["name"] for index in _inspector().get_indexes("candidates")}
        if _INDEX not in indexes:
            op.create_index(_INDEX, "candidates", ["email_key"], unique=True)

    if not _inspector().has_table("cv_uploads"):
        op.create_table(
            "cv_uploads",
            sa.Column("task_id", sa.String(length=36), primary_key=True),
            sa.Column("created_by_user_id", sa.String(length=36), nullable=True),
            sa.Column("file_name", sa.String(length=255), nullable=False),
            sa.Column("content", sa.LargeBinary(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_cv_uploads_created_by_user_id", "cv_uploads", ["created_by_user_id"])
        op.create_index("ix_cv_uploads_created_at", "cv_uploads", ["created_at"])


def downgrade() -> None:
    if _inspector().has_table("cv_uploads"):
        op.drop_table("cv_uploads")
    if _has_column("candidates", "email_key"):
        indexes = {index["name"] for index in _inspector().get_indexes("candidates")}
        if _INDEX in indexes:
            op.drop_index(_INDEX, table_name="candidates")
        op.drop_column("candidates", "email_key")
