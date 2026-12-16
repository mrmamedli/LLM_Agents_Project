"""Subject-scoped lexical and semantic retrieval with reciprocal rank fusion."""

import asyncio
import logging
import re
from collections import OrderedDict
from uuid import UUID

import bm25s  # type: ignore[import-untyped]
import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import DocumentFile, StoredPassage
from app.schemas import MaterialSource
from app.services import embeddings
from app.statuses import FileStatus

logger = logging.getLogger(__name__)
WORDS = re.compile(r"[^\W_]+")
STOP_WORDS = frozenset(
    [
        "что",
        "как",
        "кто",
        "где",
        "когда",
        "какой",
        "какая",
        "какие",
        "какое",
        "чем",
        "чего",
        "для",
        "это",
        "этой",
        "этот",
        "этих",
        "так",
        "такой",
        "такое",
        "почему",
        "можно",
        "нужно",
        "мне",
        "про",
        "или",
        "при",
        "расскажи",
        "объясни",
        "the",
        "and",
        "for",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "how",
        "does",
        "about",
        "this",
        "that",
        "are",
        "explain",
        "tell",
    ]
)


def search_terms(text: str) -> list[str]:
    words = WORDS.findall(text.casefold().replace("ё", "е"))  # noqa: RUF001
    # Match common inflections via prefixes and keep short acronyms and numbers whole.
    return [
        word[:5] if len(word) >= 5 and word.isalpha() else word
        for word in words
        if (len(word) >= 2 or word.isdecimal()) and word not in STOP_WORDS
    ]


class BM25Index:
    def __init__(self, rows: list[tuple[int, str]]) -> None:
        self.ids = [key for key, _ in rows]
        corpus = [search_terms(text) for _, text in rows]
        self.engine = bm25s.BM25(method="lucene", k1=1.2, b=0.75) if any(corpus) else None
        if self.engine is not None:
            self.engine.index(corpus, show_progress=False)

    def search(self, question: str, limit: int) -> list[int]:
        terms = sorted(set(search_terms(question)))
        if not terms or self.engine is None:
            return []
        scores = self.engine.get_scores(terms)
        ranked = np.argsort(-scores, kind="stable")[:limit]
        return [self.ids[i] for i in ranked if scores[i] > 0]


# Extraction publishes each file's immutable passages in one transaction. A new
# or deleted file changes the key, even when another process did the work.
_indexes: OrderedDict[UUID, tuple[tuple[UUID, ...], BM25Index]] = OrderedDict()


async def _subject_index(db: AsyncSession, subject_id: UUID) -> tuple[BM25Index | None, int, bool]:
    model = get_settings().embedding_model
    passages = select(StoredPassage.id).where(StoredPassage.file_id == DocumentFile.id)
    files = (
        await db.execute(
            select(
                DocumentFile.id,
                DocumentFile.status,
                passages.exists().label("indexed"),
                passages.where(StoredPassage.embedding_model == model).exists().label("embedded"),
            )
            .where(DocumentFile.subject_id == subject_id)
            .order_by(DocumentFile.id)
        )
    ).all()
    file_ids = tuple(row.id for row in files if row.indexed)
    unreadable = sum(
        1
        for row in files
        if not row.indexed and row.status not in (FileStatus.UPLOADED, FileStatus.PROCESSING)
    )
    has_vectors = any(row.embedded for row in files)
    if not file_ids:
        await db.commit()
        _indexes.pop(subject_id, None)
        return None, unreadable, False
    cached = _indexes.get(subject_id)
    if cached and cached[0] == file_ids:
        _indexes.move_to_end(subject_id)
        await db.commit()
        return cached[1], unreadable, has_vectors

    rows = (
        await db.execute(
            select(StoredPassage.id, StoredPassage.content)
            .join(DocumentFile)
            .where(DocumentFile.subject_id == subject_id, StoredPassage.file_id.in_(file_ids))
            .order_by(DocumentFile.created_at, DocumentFile.id, StoredPassage.position)
        )
    ).all()
    await db.commit()
    index = await asyncio.to_thread(BM25Index, [(row[0], row[1]["text"]) for row in rows])
    _indexes[subject_id] = (file_ids, index)
    _indexes.move_to_end(subject_id)
    if len(_indexes) > 16:
        _indexes.popitem(last=False)
    return index, unreadable, has_vectors


async def _semantic(db: AsyncSession, subject_id: UUID, question: str, limit: int) -> list[int]:
    settings = get_settings()
    try:
        (vector,) = await embeddings.embed([question], timeout=settings.rag_query_timeout_seconds)
    except embeddings.EmbeddingUnavailable:
        logger.warning("Query embedding unavailable, using BM25 only")
        return []
    distance = StoredPassage.embedding.cosine_distance(vector)
    results = await db.scalars(
        select(StoredPassage.id)
        .join(DocumentFile)
        .where(
            DocumentFile.subject_id == subject_id,
            StoredPassage.embedding_model == settings.embedding_model,
            distance <= 1 - settings.rag_min_similarity,
        )
        .order_by(distance, StoredPassage.id)
        .limit(limit)
    )
    return list(results)


def fuse(lexical: list[int], semantic: list[int], limit: int) -> list[int]:
    scores: dict[int, float] = {}
    for ranking in (lexical, semantic):
        for rank, key in enumerate(ranking, start=1):
            scores[key] = scores.get(key, 0.0) + 1 / (60 + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)[:limit]


async def retrieve(
    db: AsyncSession, subject_id: UUID, question: str
) -> tuple[list[MaterialSource], int]:
    index, unreadable, has_vectors = await _subject_index(db, subject_id)
    if index is None:
        return [], unreadable
    limit = get_settings().rag_max_sources
    candidates = max(15, limit)
    lexical = await asyncio.to_thread(index.search, question, candidates)
    semantic = []
    if has_vectors and db.get_bind().dialect.name == "postgresql":
        semantic = await _semantic(db, subject_id, question, candidates)
    ids = fuse(lexical, semantic, limit)
    if not ids:
        await db.commit()
        return [], unreadable
    rows = await db.execute(
        select(StoredPassage, DocumentFile.filename)
        .join(DocumentFile)
        .where(DocumentFile.subject_id == subject_id, StoredPassage.id.in_(ids))
    )
    by_id = {row.id: (row.content, row.file_id, filename) for row, filename in rows}
    await db.commit()
    sources: list[MaterialSource] = []
    for key in ids:
        if key not in by_id:
            continue  # File deleted while the query embedding was being computed.
        item, file_id, filename = by_id[key]
        sources.append(
            MaterialSource(
                number=len(sources) + 1,
                file_id=file_id,
                filename=filename,
                excerpt=item["text"],
                **(
                    {"page": item["page"]}
                    if "page" in item
                    else {"start_ms": item["start_ms"], "end_ms": item["end_ms"]}
                ),
            )
        )
    return sources, unreadable
