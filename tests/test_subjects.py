from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from studyhub_core.config import Settings
from studyhub_core.models import Subject
from tests.conftest import AuthorizedSession, AuthorizedSessionFactory, TestSessionFactory


async def test_subject_endpoints_require_authentication(client: AsyncClient) -> None:
    subject_id = "00000000-0000-0000-0000-000000000001"

    assert (await client.get("/api/subjects")).status_code == 401
    assert (await client.post("/api/subjects", json={"name": "Physics"})).status_code == 401
    assert (await client.delete(f"/api/subjects/{subject_id}")).status_code == 401


async def test_create_and_list_subjects_for_current_user(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    authorized_session_factory: AuthorizedSessionFactory,
    test_session_factory: TestSessionFactory,
) -> None:
    other = await authorized_session_factory("other@example.com", "other-session")
    async with test_session_factory() as db:
        db.add(Subject(user_id=other.user.id, name="Private subject"))
        await db.commit()

    first = await client.post(
        "/api/subjects",
        json={"name": "Physics"},
        headers=authorized_session.headers,
    )
    second = await client.post(
        "/api/subjects",
        json={"name": "Mathematics"},
        headers=authorized_session.headers,
    )

    assert first.status_code == second.status_code == 201
    assert first.json()["name"] == "Physics"
    assert second.json()["name"] == "Mathematics"
    listed = await client.get(
        "/api/subjects",
        headers=authorized_session.headers,
    )
    assert listed.status_code == 200
    assert [subject["name"] for subject in listed.json()] == ["Physics", "Mathematics"]

    async with test_session_factory() as db:
        stored = list(
            await db.scalars(select(Subject).where(Subject.user_id == authorized_session.user.id))
        )
    assert [subject.name for subject in stored] == ["Physics", "Mathematics"]


async def test_delete_subject_is_scoped_to_current_user(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    authorized_session_factory: AuthorizedSessionFactory,
    test_session_factory: TestSessionFactory,
) -> None:
    other = await authorized_session_factory("other@example.com", "other-session")
    async with test_session_factory() as db:
        subject = Subject(user_id=authorized_session.user.id, name="Physics")
        db.add(subject)
        await db.commit()
        subject_id = subject.id

    foreign_delete = await client.delete(
        f"/api/subjects/{subject_id}",
        headers=other.headers,
    )
    assert foreign_delete.status_code == 404

    owner_delete = await client.delete(
        f"/api/subjects/{subject_id}",
        headers=authorized_session.headers,
    )
    assert owner_delete.status_code == 204
    assert owner_delete.content == b""

    repeated_delete = await client.delete(
        f"/api/subjects/{subject_id}",
        headers=authorized_session.headers,
    )
    assert repeated_delete.status_code == 404

    async with test_session_factory() as db:
        assert await db.get(Subject, subject_id) is None


async def test_search_subject_materials(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    authorized_session_factory: AuthorizedSessionFactory,
) -> None:
    owner = authorized_session.headers
    other = await authorized_session_factory("other@example.com", "other-session")
    subject = await client.post("/api/subjects", json={"name": "History"}, headers=owner)
    url = f"/api/subjects/{subject.json()['id']}/search"
    payload = {"question": "Sundial"}

    assert (await client.post(url, json=payload)).status_code == 401
    assert (await client.post(url, json=payload, headers=other.headers)).status_code == 404
    assert (await client.post(url, json={"question": " "}, headers=owner)).status_code == 422
    result = await client.post(url, json=payload, headers=owner)
    assert result.status_code == 200
    assert result.json() == {"sources": [], "unreadable_files": 0}


async def test_delete_subject_removes_only_its_uploads(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    authorized_session_factory: AuthorizedSessionFactory,
    test_settings: Settings,
) -> None:
    owner = authorized_session.headers
    other = await authorized_session_factory("other@example.com", "other-session")
    subject = await client.post("/api/subjects", json={"name": "History"}, headers=owner)
    url = f"/api/subjects/{subject.json()['id']}"
    other_subject = await client.post("/api/subjects", json={"name": "Math"}, headers=owner)
    kept_url = f"/api/subjects/{other_subject.json()['id']}"
    for target, filename, mime in [
        (url, "lecture.pdf", "application/pdf"),
        (url, "lecture.mp4", "video/mp4"),
        (url, "missing.wav", "audio/wav"),
        (kept_url, "lecture.pdf", "application/pdf"),
    ]:
        response = await client.post(
            f"{target}/files", files={"file": (filename, target.encode(), mime)}, headers=owner
        )
        assert response.status_code == 202

    root = test_settings.storage_path
    assert (await client.delete(url, headers=other.headers)).status_code == 404
    assert len(list(root.iterdir())) == 4
    next(root.glob("*.wav")).unlink()
    assert (await client.delete(url, headers=owner)).status_code == 204
    assert [path.read_bytes() for path in root.iterdir()] == [kept_url.encode()]


async def test_delete_subject_preserves_sources_on_rollback(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = authorized_session.headers
    subject = await client.post("/api/subjects", json={"name": "History"}, headers=headers)
    url = f"/api/subjects/{subject.json()['id']}"
    uploaded = await client.post(
        f"{url}/files", files={"file": ("notes.pdf", b"notes", "application/pdf")}, headers=headers
    )
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", AsyncMock(side_effect=RuntimeError("commit failed")))
        with pytest.raises(RuntimeError, match="commit failed"):
            await client.delete(url, headers=headers)
    source = await client.get(f"/api/files/{uploaded.json()['id']}/source", headers=headers)
    assert source.status_code == 200 and source.content == b"notes"
