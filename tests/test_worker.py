import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import AsyncClient
from langchain_core.messages import SystemMessage
from pydantic import SecretStr, ValidationError
from sqlalchemy import select, update

from studyhub_core.config import get_settings
from studyhub_core.models import DocumentFile, MaterialPassage, StoredPassage
from studyhub_core.statuses import FileStatus, ProcessingStage
from tests.conftest import AuthorizedSession
from tests.test_files import create_document, create_subject
from workers import analysis
from workers.analysis import run_analysis
from workers.extraction import pipeline
from workers.extraction.pipeline import run_extraction
from workers.file_queue import Job, Sessions, claim, publish_passages, renew


async def expire(sessions: Sessions, job: Job) -> None:
    async with sessions.begin() as db:
        await db.execute(
            update(DocumentFile)
            .where(DocumentFile.id == job.file_id)
            .values(lease_until=datetime.now(UTC) - timedelta(minutes=5))
        )


@pytest.mark.usefixtures("database")
async def test_claim_renew_and_exhaust_crash_retries(
    test_session_factory: Sessions, authorized_session: AuthorizedSession
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    doc = await create_document(sessions, subject.id)
    max_attempts = get_settings().worker_max_attempts
    for _ in range(max_attempts):
        job = await claim(sessions, ProcessingStage.EXTRACTION)
        assert job is not None and job.file_id == doc.id
        assert await claim(sessions, ProcessingStage.EXTRACTION) is None
        assert await renew(sessions, job)
        await expire(sessions, job)
        assert not await renew(sessions, job)
    assert await claim(sessions, ProcessingStage.EXTRACTION) is None
    async with sessions() as db:
        row = await db.get(DocumentFile, doc.id)
        assert row and row.status == FileStatus.FAILED and row.error
        assert row.attempts == max_attempts and row.lease_until is None


@pytest.mark.usefixtures("database")
@pytest.mark.parametrize("old_worker_fails", [False, True])
async def test_stale_worker_cannot_overwrite_recovered_job(
    test_session_factory: Sessions,
    authorized_session: AuthorizedSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    old_worker_fails: bool,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    doc = await create_document(sessions, subject.id)
    extract = Mock(return_value=[{"text": "source", "page": 1}])
    monkeypatch.setattr(pipeline, "index_material", extract)
    assert await run_extraction(sessions, tmp_path)
    started, finish = asyncio.Event(), asyncio.Event()

    async def delayed_analysis(*_: object) -> tuple[str, str, list[str], list[object]]:
        started.set()
        await finish.wait()
        if old_worker_fails:
            raise RuntimeError("stale failure")
        return "lecture", "stale", [], []

    monkeypatch.setattr(analysis, "analyse", delayed_analysis)
    async with asyncio.TaskGroup() as group:
        group.create_task(run_analysis(sessions))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            async with sessions() as db:
                row = await db.get(DocumentFile, doc.id)
                assert row and row.run_id and row.attempts == 1
                job = Job(doc.id, row.run_id, ProcessingStage.ANALYSIS)
            await expire(sessions, job)
            monkeypatch.setattr(
                analysis, "analyse", AsyncMock(return_value=("lecture", "new", [], []))
            )
            assert await run_analysis(sessions)
            assert not await renew(sessions, job)
        finally:
            finish.set()
    extract.assert_called_once()
    async with sessions() as db:
        row = await db.get(DocumentFile, doc.id)
        assert row and row.status == FileStatus.PROCESSED and row.run_id != job.run_id
        assert row.summary_text == "new" and row.error is None
        assert row.lease_until is None and row.attempts == 2


async def test_agent_and_reprocess_share_one_job(
    client: AsyncClient, authorized_session: AuthorizedSession, test_session_factory: Sessions
) -> None:
    subject = await create_subject(test_session_factory, authorized_session.user.id)
    doc = await create_document(test_session_factory, subject.id, status=FileStatus.PROCESSED)
    headers = authorized_session.headers
    payload = {"file_id": str(doc.id)}
    response = await client.post("/api/agent/run", json=payload, headers=headers)
    assert response.status_code == 202 and response.json()["status"] == "queued"
    job = await claim(test_session_factory, ProcessingStage.EXTRACTION)
    assert job is not None
    again = await client.post("/api/agent/run", json=payload, headers=headers)
    assert again.json()["status"] == "processing"
    assert (await client.post(f"/api/files/{doc.id}/reprocess", headers=headers)).status_code == 202
    assert await claim(test_session_factory, ProcessingStage.EXTRACTION) is None
    assert await renew(test_session_factory, job)


async def test_sync_agent_waits_for_worker(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    test_session_factory: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    subject = await create_subject(test_session_factory, authorized_session.user.id)
    doc = await create_document(test_session_factory, subject.id, status=FileStatus.PROCESSED)
    monkeypatch.setattr(
        pipeline, "index_material", Mock(return_value=[{"text": "sample", "page": 1}])
    )
    monkeypatch.setattr(analysis, "analyse", AsyncMock(return_value=("lecture", "summary", [], [])))

    async def worker() -> None:
        while not await run_extraction(test_session_factory, tmp_path):
            await asyncio.sleep(0.05)
        assert await run_analysis(test_session_factory)

    async with asyncio.timeout(5):
        response, _ = await asyncio.gather(
            client.post(
                "/api/agent/run",
                json={"file_id": str(doc.id), "sync": True},
                headers=authorized_session.headers,
            ),
            worker(),
        )
    payload = response.json()
    assert payload["status"] == "processed" and payload["run_id"]
    assert payload["deadlines_saved"] == 0 and payload["summary_saved"]


async def test_postgres_workers_skip_locks_and_claim_once(
    test_session_factory: Sessions,
    authorized_session: AuthorizedSession,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    first = await create_document(sessions, subject.id)
    second = await create_document(sessions, subject.id)
    async with sessions.begin() as db:
        await db.scalar(select(DocumentFile).where(DocumentFile.id == first.id).with_for_update())
        job = await asyncio.wait_for(claim(sessions, ProcessingStage.EXTRACTION), timeout=5)
        assert job is not None and job.file_id == second.id
        assert await renew(sessions, job)
    claims = await asyncio.gather(*(claim(sessions, ProcessingStage.EXTRACTION) for _ in range(6)))
    assert [j.file_id for j in claims if j] == [first.id]
    await expire(sessions, job)
    recovered = await claim(sessions, ProcessingStage.EXTRACTION)
    assert recovered and recovered.file_id == second.id and recovered != job
    assert not await renew(sessions, job)


@pytest.mark.parametrize("include_valid", [False, True])
async def test_analysis_skips_invalid_deadlines(
    monkeypatch: pytest.MonkeyPatch, include_valid: bool
) -> None:
    valid: dict[str, object] = {
        "title": "Report",
        "due_date": "2026-12-20",
        "date_note": None,
        "requirements": [],
        "passage": 1,
        "quote": "Report due December 20",
    }
    deadlines = [{**valid, "passage": None, "quote": None}]
    if include_valid:
        deadlines.append(valid)
    raw = json.dumps(
        {"doc_type": "lecture", "summary": "Notes", "key_terms": ["LLM"], "deadlines": deadlines}
    )
    monkeypatch.setattr(get_settings(), "openai_api_key", SecretStr("test"))
    model = Mock()
    model.return_value.ainvoke = AsyncMock(return_value=Mock(text=raw))
    monkeypatch.setattr(analysis, "ChatOpenAI", model)

    doc_type, summary, terms, saved = await analysis.analyse(
        [{"text": "Report due December 20", "page": 3}]
    )

    assert (doc_type, summary, terms) == ("lecture", "Notes [стр. 3]", ["LLM"])
    model.return_value.ainvoke.assert_awaited_once()
    assert [item.model_dump(mode="json") for item, _ in saved] == ([valid] if include_valid else [])


@pytest.mark.parametrize(
    ("due_date", "dtstart"),
    [
        ("2026-12-22", "DTSTART;VALUE=DATE:20261222"),
        ("2026-12-22T18:00:00", "DTSTART;TZID=Europe/Moscow:20261222T180000"),
        ("2026-12-22T00:00:00", "DTSTART;TZID=Europe/Moscow:20261222T000000"),
    ],
)
async def test_extracted_deadline_keeps_time_in_card_and_calendar(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    test_session_factory: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    due_date: str,
    dtstart: str,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    doc = await create_document(sessions, subject.id)
    job = await claim(sessions, ProcessingStage.EXTRACTION)
    assert job is not None
    quote = f"Submit the report by {due_date}."
    await publish_passages(sessions, job, [{"text": quote, "page": 3}])
    deadline: dict[str, object] = {
        "title": "Report",
        "due_date": due_date,
        "date_note": None,
        "requirements": [],
        "passage": 1,
        "quote": quote,
    }
    raw = json.dumps(
        {"doc_type": "assignment", "summary": "Notes", "key_terms": [], "deadlines": [deadline]}
    )
    monkeypatch.setattr(get_settings(), "openai_api_key", SecretStr("test"))
    model = Mock()
    model.return_value.ainvoke = AsyncMock(return_value=Mock(text=raw))
    monkeypatch.setattr(analysis, "ChatOpenAI", model)

    assert await run_analysis(sessions)
    headers = authorized_session.headers
    card = (await client.get(f"/api/files/{doc.id}", headers=headers)).json()
    (saved,) = card["deadlines"]
    assert saved["due_date"] == (due_date + "+03:00" if "T" in due_date else due_date)
    assert saved["source_page"] == 3
    assert saved["status"] == "detected"
    assert dtstart in (await client.get("/api/calendar.ics", headers=headers)).text


async def test_analysis_retries_invalid_json_for_current_batch() -> None:
    raw = '{"doc_type":"lecture","summary":"Notes","key_terms":[],"deadlines":[]}'
    model = Mock()
    model.ainvoke = AsyncMock(side_effect=[Mock(text='{"$defs": {}}\n' + raw), Mock(text=raw)])
    result = await analysis._analyse_batch(model, SystemMessage("prompt"), "source", retries=1)
    assert result.summary == "Notes"
    assert model.ainvoke.await_count == 2
    assert model.ainvoke.await_args.args[0][-1].text.endswith("source")


async def test_analysis_rejects_invalid_deadline_list_after_retries() -> None:
    raw = '{"doc_type":"lecture","summary":"Notes","key_terms":[],"deadlines":null}'
    model = Mock()
    model.ainvoke = AsyncMock(return_value=Mock(text=raw))
    with pytest.raises(ValidationError, match="deadlines"):
        await analysis._analyse_batch(model, SystemMessage("prompt"), "source", retries=1)
    assert model.ainvoke.await_count == 2


async def test_analysis_failure_requeues_only_analysis(
    client: AsyncClient,
    test_session_factory: Sessions,
    authorized_session: AuthorizedSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    doc = await create_document(sessions, subject.id)
    extract = Mock(return_value=[{"text": "source", "page": 1}])
    monkeypatch.setattr(pipeline, "index_material", extract)
    monkeypatch.setattr(analysis, "analyse", AsyncMock(side_effect=RuntimeError("model offline")))

    assert await run_extraction(sessions, tmp_path)
    async with sessions() as db:
        row = await db.get(DocumentFile, doc.id)
        assert row and row.status is FileStatus.PROCESSING
        assert row.processing_stage is ProcessingStage.ANALYSIS
        assert row.run_id is None and row.lease_until is None and row.attempts == 0
    assert await run_analysis(sessions)
    async with sessions() as db:
        row = await db.get(DocumentFile, doc.id)
        assert row and row.status is FileStatus.FAILED
        assert row.processing_stage is ProcessingStage.ANALYSIS
        assert row.error and row.attempts == 1

    response = await client.post(
        f"/api/files/{doc.id}/reprocess", headers=authorized_session.headers
    )
    assert response.status_code == 202
    assert await claim(sessions, ProcessingStage.EXTRACTION) is None
    monkeypatch.setattr(analysis, "analyse", AsyncMock(return_value=("lecture", "ok", [], [])))
    assert await run_analysis(sessions)
    async with sessions() as db:
        row = await db.get(DocumentFile, doc.id)
        assert row and row.status is FileStatus.PROCESSED
        assert row.attempts == 1 and row.processing_stage is None and row.error is None
    extract.assert_called_once()


async def test_expired_extractor_cannot_overwrite_passages_or_reset_llm_lease(
    test_session_factory: Sessions,
    authorized_session: AuthorizedSession,
) -> None:
    sessions = test_session_factory
    subject = await create_subject(sessions, authorized_session.user.id)
    doc = await create_document(sessions, subject.id)
    first = await claim(sessions, ProcessingStage.EXTRACTION)
    assert first
    await expire(sessions, first)
    second = await claim(sessions, ProcessingStage.EXTRACTION)
    assert second and second.file_id == doc.id
    await publish_passages(sessions, second, [{"text": "new", "page": 1}])
    llm = await claim(sessions, ProcessingStage.ANALYSIS)
    assert llm and llm.file_id == doc.id
    await publish_passages(sessions, first, [{"text": "old", "page": 1}])
    assert await renew(sessions, llm)
    assert not await renew(sessions, first)
    async with sessions() as db:
        passages = list(await db.scalars(select(StoredPassage.content)))
        assert passages == [{"text": "new", "page": 1}]


@pytest.mark.parametrize("via_agent", [False, True])
@pytest.mark.parametrize(
    ("due_date", "status"), [("2026-12-29T16:30", "confirmed"), (None, "undefined")]
)
async def test_reanalysis_preserves_edited_deadline_without_duplicate(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    test_session_factory: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    via_agent: bool,
    due_date: str | None,
    status: str,
) -> None:
    sessions = test_session_factory
    headers = authorized_session.headers
    subject = await create_subject(sessions, authorized_session.user.id)
    doc = await create_document(sessions, subject.id)
    url = f"/api/files/{doc.id}"
    passage: MaterialPassage = {"text": "Report due December 28. Exam on December 30.", "page": 2}
    job = await claim(sessions, ProcessingStage.EXTRACTION)
    assert job is not None
    await publish_passages(sessions, job, [passage])
    report = analysis.ExtractedDeadline(
        title="Report",
        due_date=date(2026, 12, 28),
        date_note=None,
        requirements=[],
        passage=1,
        quote=passage["text"],
    )
    analyse = AsyncMock(return_value=("assignment", "Notes", [], [(report, passage)]))
    monkeypatch.setattr(analysis, "analyse", analyse)
    assert await run_analysis(sessions)
    (original,) = (await client.get(url, headers=headers)).json()["deadlines"]
    edited = await client.patch(
        f"/api/deadlines/{original['id']}",
        json={"due_date": due_date, "status": status},
        headers=headers,
    )
    assert edited.status_code == 200
    if via_agent:
        queued = await client.post("/api/agent/run", json={"file_id": str(doc.id)}, headers=headers)
    else:
        queued = await client.post(f"{url}/reprocess", headers=headers)
    assert queued.status_code == 202
    assert (await client.get(url, headers=headers)).json()["deadlines"] == [edited.json()]

    # A model can rename the same task or cite one sentence for multiple deadlines.
    repeated = report if via_agent else report.model_copy(update={"title": "Submit report"})
    exam = analysis.ExtractedDeadline(
        title="Exam",
        due_date=date(2026, 12, 30),
        date_note=None,
        requirements=[],
        passage=1,
        quote=passage["text"] if via_agent else "Exam on December 30.",
    )
    analyse.return_value = ("assignment", "New notes", [], [(exam, passage), (repeated, passage)])
    assert await run_analysis(sessions)
    card = (await client.get(url, headers=headers)).json()
    assert card["summary"]["text"] == "New notes"
    assert len(card["deadlines"]) == 2
    assert edited.json() in card["deadlines"]
    assert any(item["title"] == "Exam" for item in card["deadlines"])
    ics = (await client.get("/api/calendar.ics", headers=headers)).text
    assert "DTSTART;VALUE=DATE:20261228" not in ics
    assert ("20261229T163000" in ics) == (due_date is not None)


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("Сдайте работу до 22 декабря 2026 года, 18:00.", "2026-12-22T18:00:00+09:00"),
        ("Сдайте работу до 22 декабря 2026 года, 18:00 МСК.", "2026-12-23T00:00:00+09:00"),  # noqa: RUF001
    ],
)
async def test_analysis_uses_upload_timezone_unless_source_specifies_one(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    test_session_factory: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    quote: str,
    expected: str,
) -> None:
    subject = await create_subject(test_session_factory, authorized_session.user.id)
    headers = authorized_session.headers
    uploaded = await client.post(
        f"/api/subjects/{subject.id}/files",
        params={"timezone": "Asia/Tokyo"},
        files={"file": ("homework.pdf", b"%PDF-1.4", "application/pdf")},
        headers=headers,
    )
    assert uploaded.status_code == 202
    job = await claim(test_session_factory, ProcessingStage.EXTRACTION)
    assert job is not None
    passage: MaterialPassage = {"text": quote, "page": 3}
    await publish_passages(test_session_factory, job, [passage])
    deadline = analysis.ExtractedDeadline(
        title="Report",
        due_date=datetime(2026, 12, 22, 18),
        date_note=None,
        requirements=[],
        passage=1,
        quote=quote,
    )
    monkeypatch.setattr(
        analysis,
        "analyse",
        AsyncMock(return_value=("assignment", "Notes", [], [(deadline, passage)])),
    )
    assert await run_analysis(test_session_factory)
    file_url = f"/api/files/{job.file_id}"
    card = await client.get(file_url, params={"timezone": "Asia/Tokyo"}, headers=headers)
    assert card.json()["deadlines"][0]["due_date"] == expected
