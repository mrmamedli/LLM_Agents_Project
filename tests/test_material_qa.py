from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID

import pymupdf
import pytest
from httpx import AsyncClient

from app.models import MaterialPassage
from app.services import material_qa
from app.services.material_qa import Passage
from tests.conftest import AuthorizedSession, AuthorizedSessionFactory


def pdf_with_text(path: Path, text: str, page_number: int = 1) -> bytes:
    with pymupdf.open() as pdf:  # type: ignore[no-untyped-call]
        for _ in range(page_number - 1):
            pdf.new_page()
        page = pdf.new_page()
        page.insert_text((72, 72), text)
        pdf.save(path)
    return path.read_bytes()


async def test_answers_from_pdf_beyond_page_twenty_and_reuses_index(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    authorized_session_factory: AuthorizedSessionFactory,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Exercise lazy indexing for files uploaded before background processing existed.
    monkeypatch.setattr("app.routers.files.process_file", AsyncMock())
    headers = authorized_session.headers
    subject = await client.post("/api/subjects", json={"name": "History"}, headers=headers)
    subject_url = f"/api/subjects/{subject.json()['id']}"
    foreign_subject = await client.post("/api/subjects", json={"name": "Other"}, headers=headers)
    foreign_url = f"/api/subjects/{foreign_subject.json()['id']}"
    own_pdf = pdf_with_text(tmp_path / "source.pdf", "The Sundial was installed in 1842.", 21)
    other_pdf = pdf_with_text(tmp_path / "other.pdf", "The Sundial was installed in 1929.")

    uploaded = await client.post(
        f"{subject_url}/files",
        headers=headers,
        files={"file": ("lecture.pdf", own_pdf, "application/pdf")},
    )
    assert uploaded.status_code == 202
    other_upload = await client.post(
        f"{foreign_url}/files",
        headers=headers,
        files={"file": ("private.pdf", other_pdf, "application/pdf")},
    )
    assert other_upload.status_code == 202
    bad_upload = await client.post(
        f"{subject_url}/files",
        headers=headers,
        files={"file": ("damaged.pdf", b"invalid PDF", "application/pdf")},
    )
    assert bad_upload.status_code == 202

    model = AsyncMock(return_value="The sundial was installed in 1842 [1].")
    monkeypatch.setattr(material_qa, "generate_answer", model)
    question = {"question": "When was the sundial installed?"}
    url = f"{subject_url}/questions"

    stranger = await authorized_session_factory("stranger@example.com", "stranger-session")
    assert (await client.post(url, json=question)).status_code == 401
    assert (await client.post(url, json=question, headers=stranger.headers)).status_code == 404
    assert (await client.post(url, json={"question": "  "}, headers=headers)).status_code == 422
    model.assert_not_awaited()

    response = await client.post(url, json=question, headers=headers)
    assert response.status_code == 200
    assert response.json() == {
        "answer": "The sundial was installed in 1842 [1].",
        "sources": [
            {
                "number": 1,
                "file_id": uploaded.json()["id"],
                "filename": "lecture.pdf",
                "page": 21,
                "excerpt": "The Sundial was installed in 1842.",
            },
        ],
        "unreadable_files": 1,
    }
    assert model.await_args is not None
    assert len(model.await_args.args[1]) == 1

    paths: list[Path] = []
    original_index = material_qa.index_pdf

    def count_pdf_reads(path: Path) -> list[MaterialPassage]:
        paths.append(path)
        return original_index(path)

    monkeypatch.setattr(material_qa, "index_pdf", count_pdf_reads)
    model.reset_mock()
    response = await client.post(url, json={"question": "What is photosynthesis?"}, headers=headers)
    assert response.json() == {"answer": None, "sources": [], "unreadable_files": 1}
    assert len(paths) == 1  # Only the damaged PDF is retried.
    model.assert_not_awaited()

    model.return_value = "It happened in 1929 [99]."
    response = await client.post(url, json=question, headers=headers)
    assert response.json() == {"answer": None, "sources": [], "unreadable_files": 1}


def test_retrieval_matches_russian_word_endings_and_ranks_relevant_fragments() -> None:
    file_id = UUID(int=1)
    relevant = Passage(file_id, "lecture.pdf", 2, "Градиентным спуском обучают модели.")
    unrelated = Passage(file_id, "lecture.pdf", 1, "Расписание семинаров.")
    assert material_qa.retrieve("Что такое градиентный спуск?", [unrelated, relevant]) == [relevant]
