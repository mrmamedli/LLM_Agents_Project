from collections.abc import Iterator
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient

from app.services import material_qa
from studyhub_core.config import Settings
from studyhub_core.models import MaterialPassage
from tests.conftest import AuthorizedSession, TestSessionFactory
from workers import analysis
from workers.analysis import ExtractedDeadline, _batches, run_analysis
from workers.extraction import pipeline
from workers.extraction.pipeline import run_extraction


def test_analysis_batches_cover_passages_from_all_pages() -> None:
    passages: list[MaterialPassage] = [
        {"text": "source " * 120, "page": number} for number in range(1, 41)
    ]
    blocks = list(_batches(passages))
    assert len(blocks) > 1
    assert [item["page"] for batch in blocks for item in batch.values()] == list(range(1, 41))


@pytest.mark.parametrize(
    ("filename", "content_type"),
    [("lecture.M4A", "audio/mp4"), ("lecture.MP4", "video/mp4"), ("lecture.webm", "video/webm")],
)
async def test_recording_shares_passages_across_analysis_and_rag(
    filename: str,
    content_type: str,
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    test_session_factory: TestSessionFactory,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    passage: MaterialPassage = {
        "text": "The sundial project is due on 14 December 2026.",
        "start_ms": 1200,
        "end_ms": 4600,
    }
    extracted: list[Path] = []

    def fake_audio(path: Path, max_chars: int) -> Iterator[MaterialPassage]:
        assert path.suffix == Path(filename).suffix.lower()
        extracted.append(path)
        yield passage

    deadline = ExtractedDeadline(
        title="Sundial project",
        due_date=date(2026, 12, 14),
        date_note="14 December 2026",
        requirements=[],
        passage=1,
        quote=passage["text"],
    )
    analyse = AsyncMock(return_value=("lecture", "Study notes", [], [(deadline, passage)]))
    monkeypatch.setattr(analysis, "analyse", analyse)
    monkeypatch.setattr(pipeline, "iter_audio_passages", fake_audio)
    monkeypatch.setattr(
        material_qa, "generate_answer", AsyncMock(return_value="The deadline is 14 December [1].")
    )

    headers = authorized_session.headers
    subject = await client.post("/api/subjects", json={"name": "History"}, headers=headers)
    subject_url = f"/api/subjects/{subject.json()['id']}"
    data = b"mock audio bytes"
    uploaded = await client.post(
        f"{subject_url}/files",
        files={"file": (filename, data, content_type)},
        headers=headers,
    )
    assert uploaded.status_code == 202
    file_id = uploaded.json()["id"]
    file_url = f"/api/files/{file_id}"

    assert not extracted
    assert not await run_analysis(test_session_factory)
    assert await run_extraction(test_session_factory, test_settings.storage_path)
    analyse.assert_not_awaited()
    assert (await client.get(file_url, headers=headers)).json()["file"]["status"] == "processing"
    assert await run_analysis(test_session_factory)
    assert (await client.post(f"{file_url}/reprocess", headers=headers)).status_code == 202
    assert not await run_extraction(test_session_factory, test_settings.storage_path)
    assert await run_analysis(test_session_factory)
    assert not await run_analysis(test_session_factory)
    card = (await client.get(file_url, headers=headers)).json()
    assert card["file"]["status"] == "processed"
    assert card["summary"]["text"] == "Study notes"
    assert len(card["deadlines"]) == 1
    saved = card["deadlines"][0]
    assert saved["source_page"] is None
    assert (saved["source_start_ms"], saved["source_end_ms"]) == (1200, 4600)

    answer = await client.post(
        f"{subject_url}/questions",
        json={"question": "When is the sundial project due?"},
        headers=headers,
    )
    assert answer.status_code == 200
    assert answer.json()["sources"] == [
        {
            "number": 1,
            "file_id": file_id,
            "filename": filename,
            "start_ms": 1200,
            "end_ms": 4600,
            "excerpt": passage["text"],
        }
    ]
    assert len(extracted) == 1
    assert analyse.await_count == 2

    assert (await client.get(f"{file_url}/source")).status_code == 401
    original = await client.get(f"{file_url}/source", headers={**headers, "Range": "bytes=0-3"})
    assert original.status_code == 206
    assert original.content == data[:4]
    assert original.headers["content-type"] == content_type
