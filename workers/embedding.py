"""Backfill old and newly extracted passages without delaying analysis or chat."""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import func, or_, select

from studyhub_core import embeddings
from studyhub_core.config import get_settings
from studyhub_core.models import StoredPassage
from workers.file_queue import Sessions
from workers.runtime import run_worker

logger = logging.getLogger(__name__)


async def run_embedding(sessions: Sessions) -> bool:
    settings = get_settings()
    async with sessions.begin() as db:
        pending = (
            select(StoredPassage)
            .where(
                StoredPassage.embedding_model.is_distinct_from(settings.embedding_model),
                or_(StoredPassage.retry_at.is_(None), StoredPassage.retry_at <= func.now()),
            )
            .order_by(StoredPassage.id)
            .limit(settings.embedding_batch_size)
            .with_for_update(skip_locked=True)
        )
        rows = (await db.scalars(pending)).all()
        if not rows:
            return False
        now = await db.scalar(select(func.now()))
        assert now is not None
        # A failed or interrupted request becomes eligible again after the lease.
        retry_at = now + timedelta(seconds=settings.embedding_timeout_seconds + 30)
        for row in rows:
            row.retry_at = retry_at
        ids = [row.id for row in rows]
        texts = [row.content["text"] for row in rows]

    try:
        vectors = await embeddings.embed(texts, timeout=settings.embedding_timeout_seconds)
    except embeddings.EmbeddingUnavailable:
        logger.warning("Embedding batch failed, will retry after %s", retry_at)
        return False

    by_id = dict(zip(ids, vectors, strict=True))
    async with sessions.begin() as db:
        claimed = await db.scalars(
            select(StoredPassage)
            .where(StoredPassage.id.in_(ids), StoredPassage.retry_at == retry_at)
            .with_for_update()
        )
        for row in claimed:
            row.embedding = by_id[row.id]
            row.embedding_model = settings.embedding_model
            row.retry_at = None
    return True


if __name__ == "__main__":
    asyncio.run(run_worker(run_embedding))
