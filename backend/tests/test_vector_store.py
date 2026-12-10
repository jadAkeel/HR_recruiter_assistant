import uuid
import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.db import SessionLocal, init_db
from app.services.embedding import HashEmbeddingService
from app.services.vector_store import VectorStore
from app.core import db
from app.models.embedding import Embedding


@pytest.mark.asyncio
async def test_concurrent_first_embedding_writes_keep_one_complete_row() -> None:
    await init_db()
    entity_id = uuid.uuid4().hex
    both_read = asyncio.Event()
    reads = 0

    class ConcurrentSession(AsyncSession):
        async def execute(self, statement, *args, **kwargs):
            nonlocal reads
            result = await super().execute(statement, *args, **kwargs)
            # Force the old SELECT-then-INSERT algorithm's two readers to see
            # the missing row before either writes. An atomic upsert needs no read.
            if getattr(statement, "is_select", False):
                reads += 1
                if reads == 2:
                    both_read.set()
                await asyncio.wait_for(both_read.wait(), timeout=5)
            return result

    sessions = async_sessionmaker(db.engine, class_=ConcurrentSession, expire_on_commit=False)

    async def write(value: float, source: str) -> None:
        async with sessions() as session:
            await VectorStore(session).upsert_embedding(
                "candidate", entity_id, [value] * settings.embedding_dimension,
                metadata={"provider": "hash", "source_hash": source},
            )

    await asyncio.gather(write(0.1, "first"), write(0.2, "second"))
    async with SessionLocal() as session:
        rows = (await session.execute(select(Embedding).where(Embedding.entity_id == entity_id))).scalars().all()
    assert len(rows) == 1
    expected_value = {"first": 0.1, "second": 0.2}[rows[0].source_hash]
    assert rows[0].embedding_json == [expected_value] * settings.embedding_dimension


@pytest.mark.asyncio
async def test_embedding_update_refreshes_loaded_row_and_respects_caller_rollback() -> None:
    await init_db()
    entity_id = uuid.uuid4().hex
    async with SessionLocal() as session:
        store = VectorStore(session)
        await store.upsert_embedding("candidate", entity_id, [0.1] * settings.embedding_dimension)
        row = (await session.execute(select(Embedding).where(Embedding.entity_id == entity_id))).scalar_one()
        await store.upsert_embedding(
            "candidate", entity_id, [0.2] * settings.embedding_dimension,
            metadata={"provider": "sentence-transformers", "model_name": "updated-model", "is_fallback": False},
            commit=False,
        )
        assert row.embedding_json == [0.2] * settings.embedding_dimension
        assert row.model_name == "updated-model"
        assert row.is_fallback is False
        await session.rollback()
    async with SessionLocal() as session:
        row = (await session.execute(select(Embedding).where(Embedding.entity_id == entity_id))).scalar_one()
        assert row.embedding_json == [0.1] * settings.embedding_dimension
        assert row.provider == "hash"


@pytest.mark.asyncio
async def test_vector_store_upsert_and_query() -> None:
    """
    Checks that vector store upsert and query.
    """
    await init_db()
    embedder = HashEmbeddingService()
    entity_type = f"candidate-test-{uuid.uuid4().hex}"

    async with SessionLocal() as session:
        store = VectorStore(session)
        embeddings = await embedder.embed(["python backend developer", "data scientist"])

        await store.upsert_embedding(entity_type, "cand-1", embeddings[0])
        await store.upsert_embedding(entity_type, "cand-2", embeddings[1])

        query_result = await embedder.embed(["backend python engineer"])
        query = query_result[0]
        results = await store.query_similar(entity_type, query, top_k=2)

    assert results
    assert results[0][0] in {"cand-1", "cand-2"}


def test_vector_store_rejects_wrong_postgres_dimension() -> None:
    """
    Checks that vector store rejects wrong postgres dimension.
    """
    store = VectorStore.__new__(VectorStore)
    store.is_postgres = True

    with pytest.raises(ValueError, match="Embedding dimension mismatch"):
        store._validate_embedding_dimension([0.0] * (settings.embedding_dimension + 1))
