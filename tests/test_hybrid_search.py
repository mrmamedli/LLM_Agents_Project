from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import delete, select, update

from app.config import get_settings
from app.embedding_worker import run_embedding
from app.models import EMBEDDING_DIM, DocumentFile, StoredPassage
from app.services import embeddings, material_qa
from app.services.file_queue import Sessions
from app.services.retrieval import BM25Index, fuse, retrieve
from tests.conftest import AuthorizedSession
from tests.test_files import create_document, create_subject

MATCH = [1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2)
OTHER = [0.0, 1.0] + [0.0] * (EMBEDDING_DIM - 2)


def test_fusion_prefers_agreement_and_preserves_lexical_ties() -> None:
    assert fuse([1, 2, 3], [4, 2, 5], 3) == [2, 1, 4]
    assert fuse([], [2, 1], 6) == [2, 1]
    assert BM25Index([(1, "что как?")]).search("спуск", 6) == []
    assert BM25Index([(1, "спуск")]).search("что?", 6) == []


@pytest.mark.parametrize("vectors", [[], [[0.1]], [MATCH, OTHER], [[0.0] * EMBEDDING_DIM]])
async def test_invalid_embedding_batch(
    monkeypatch: pytest.MonkeyPatch, vectors: list[list[float]]
) -> None:
    response = httpx.Response(
        200, json={"embeddings": vectors}, request=httpx.Request("POST", "http://localhost")
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=response))
    with pytest.raises(embeddings.EmbeddingUnavailable):
        await embeddings.embed(["text"], timeout=1)


async def test_embedding_retry_and_model_change(
    test_session_factory: Sessions,
    authorized_session: AuthorizedSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    doc = await create_document(sessions, subject.id)
    async with sessions.begin() as db:
        db.add(StoredPassage(file_id=doc.id, position=1, content={"text": "Робот", "page": 3}))
    model = AsyncMock(side_effect=embeddings.EmbeddingUnavailable)
    monkeypatch.setattr(embeddings, "embed", model)
    assert not await run_embedding(sessions)
    assert not await run_embedding(sessions)
    model.assert_awaited_once()
    async with sessions.begin() as db:
        await db.execute(
            update(StoredPassage).values(retry_at=datetime.now(UTC) - timedelta(days=1))
        )
    model.side_effect = None
    model.return_value = [MATCH]
    assert await run_embedding(sessions)
    assert not await run_embedding(sessions)
    monkeypatch.setattr(get_settings(), "embedding_model", "new-model")
    assert await run_embedding(sessions)
    async with sessions() as db:
        assert await db.scalar(select(StoredPassage.embedding_model)) == "new-model"


async def test_expired_embedding_cannot_replace_newer_result(
    test_session_factory: Sessions,
    authorized_session: AuthorizedSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    doc = await create_document(sessions, subject.id)
    async with sessions.begin() as db:
        db.add(StoredPassage(file_id=doc.id, position=1, content={"text": "Робот", "page": 3}))

    async def delayed_result(texts: list[str], *, timeout: float) -> list[list[float]]:
        assert not await run_embedding(sessions)
        async with sessions.begin() as db:
            await db.execute(
                update(StoredPassage).values(
                    retry_at=None, embedding=OTHER, embedding_model="newer"
                )
            )
        return [MATCH]

    monkeypatch.setattr(embeddings, "embed", delayed_result)
    assert await run_embedding(sessions)
    async with sessions() as db:
        assert await db.scalar(select(StoredPassage.embedding_model)) == "newer"


async def test_cache_follows_file_changes(
    test_session_factory: Sessions,
    authorized_session: AuthorizedSession,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    first = await create_document(sessions, subject.id)
    async with sessions.begin() as db:
        db.add(StoredPassage(file_id=first.id, position=1, content={"text": "Солнце", "page": 1}))
    async with sessions() as db:
        assert (await retrieve(db, subject.id, "Луна"))[0] == []
    second = await create_document(sessions, subject.id)
    async with sessions.begin() as db:
        db.add(StoredPassage(file_id=second.id, position=1, content={"text": "Луна", "page": 7}))
    async with sessions() as db:
        assert (await retrieve(db, subject.id, "Луна"))[0][0].page == 7
        await db.execute(delete(DocumentFile).where(DocumentFile.id == second.id))
        await db.commit()
        assert (await retrieve(db, subject.id, "Луна"))[0] == []


@pytest.mark.skipif(not get_settings().test_postgres_url, reason="requires pgvector")
async def test_pgvector_sources_and_fallback(
    test_session_factory: Sessions,
    authorized_session: AuthorizedSession,
    monkeypatch: pytest.MonkeyPatch,
    client: httpx.AsyncClient,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    other = await create_subject(sessions, authorized_session.user.id)
    pdf = await create_document(sessions, subject.id)
    audio = await create_document(sessions, subject.id, filename="lecture.wav")
    foreign = await create_document(sessions, other.id)
    async with sessions.begin() as db:
        db.add_all(
            [
                StoredPassage(file_id=pdf.id, position=1, content={"text": "Dropout", "page": 21}),
                StoredPassage(
                    file_id=audio.id,
                    position=1,
                    content={
                        "text": "Регуляризация",
                        "start_ms": 1250,
                        "end_ms": 5250,
                    },
                ),
                StoredPassage(file_id=pdf.id, position=2, content={"text": "Океан", "page": 22}),
                StoredPassage(
                    file_id=foreign.id, position=1, content={"text": "Секрет", "page": 3}
                ),
            ]
        )

    async def embed(texts: list[str], *, timeout: float) -> list[list[float]]:
        return [OTHER if t == "Океан" else MATCH for t in texts]

    monkeypatch.setattr(embeddings, "embed", embed)
    assert await run_embedding(sessions)
    assert not await run_embedding(sessions)
    monkeypatch.setattr(material_qa, "generate_answer", AsyncMock(return_value="Ответ [1] [2]"))
    response = await client.post(
        f"/api/subjects/{subject.id}/questions",
        headers=authorized_session.headers,
        json={"question": "Как предотвратить переобучение?"},
    )
    assert response.status_code == 200
    assert response.json()["sources"] == [
        {
            "number": 1,
            "file_id": str(pdf.id),
            "filename": pdf.filename,
            "page": 21,
            "excerpt": "Dropout",
        },
        {
            "number": 2,
            "file_id": str(audio.id),
            "filename": audio.filename,
            "start_ms": 1250,
            "end_ms": 5250,
            "excerpt": "Регуляризация",
        },
    ]
    async with sessions() as db:
        with monkeypatch.context() as changed:
            changed.setattr(get_settings(), "embedding_model", "other-model")
            assert (await retrieve(db, subject.id, "Переобучение"))[0] == []
        combined, _ = await retrieve(db, subject.id, "Регуляризация")
        assert [s.file_id for s in combined] == [audio.id, pdf.id]
        monkeypatch.setattr(
            embeddings, "embed", AsyncMock(side_effect=embeddings.EmbeddingUnavailable)
        )
        fallback, _ = await retrieve(db, subject.id, "Dropout")
        assert [s.page for s in fallback] == [21]
        assert (await retrieve(db, subject.id, "Биология"))[0] == []
        await db.execute(delete(DocumentFile).where(DocumentFile.id == pdf.id))
        await db.commit()
        assert (
            await db.scalar(select(StoredPassage.id).where(StoredPassage.file_id == pdf.id)) is None
        )
