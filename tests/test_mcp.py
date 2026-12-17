import base64
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.security import LOCAL_USER_ID
from app.services import material_qa
from studyhub_core.config import Settings
from tests.conftest import AuthorizedSession, AuthorizedSessionFactory, TestSessionFactory
from tests.test_material_qa import pdf_with_text
from workers.extraction.pipeline import run_extraction

URL = "http://127.0.0.1:8000/mcp"


@pytest.fixture
def mcp_http(client: AsyncClient) -> AsyncClient:
    client.base_url = "http://127.0.0.1:8000"
    return client


async def test_mcp_authorization(
    test_app: FastAPI,
    mcp_http: AsyncClient,
    authorized_session: AuthorizedSession,
    authorized_session_factory: AuthorizedSessionFactory,
) -> None:
    client = mcp_http
    assert (await client.post(URL)).status_code == 401
    other = await authorized_session_factory("other@example.com", "other-token")
    subject = await client.post("/api/subjects", json={"name": "Private"}, headers=other.headers)
    subject_id = subject.json()["id"]
    invalid = await client.post(
        URL, headers={**other.headers, "Authorization": f"Bearer {other.token}"}
    )
    assert invalid.status_code == 401
    assert invalid.headers["www-authenticate"] == "Bearer"
    created = await client.post(
        "/api/auth/tokens", json={"name": "Codex"}, headers=authorized_session.headers
    )
    assert created.status_code == 201
    token = created.json()
    client.headers["Authorization"] = f"Bearer {token['token']}"
    async with (
        test_app.router.lifespan_context(test_app),
        streamable_http_client(URL, http_client=client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        assert (await session.initialize()).serverInfo.name == "StudyHub"
        assert (await session.call_tool("list_subjects")).structuredContent == {"result": []}
        for name, args in [
            ("list_materials", {"subject_id": subject_id}),
            ("search_materials", {"subject_id": subject_id, "query": "secret"}),
            ("create_deadline", {"deadline": {"subject_id": subject_id, "title": "Test"}}),
        ]:
            result = await session.call_tool(name, args)
            assert result.isError and "Subject not found" in str(result.content)
        client.headers.pop("Authorization")
        client.headers.update(other.headers)
        assert (await session.call_tool("list_subjects")).structuredContent == {
            "result": [subject.json()]
        }
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.post(URL)).status_code == 401
    revoked = await client.delete(
        f"/api/auth/tokens/{token['id']}", headers=authorized_session.headers
    )
    assert revoked.status_code == 204
    assert (
        await client.post(URL, headers={"Authorization": f"Bearer {token['token']}"})
    ).status_code == 401


async def test_local_mode(
    test_app: FastAPI,
    mcp_http: AsyncClient,
    authorized_session: AuthorizedSession,
    test_settings: Settings,
) -> None:
    client = mcp_http
    assert not test_settings.local_no_auth
    response = await client.post(
        "/api/subjects", json={"name": "Private"}, headers=authorized_session.headers
    )
    assert response.status_code == 201
    test_settings.local_no_auth = True
    for url in ("/api/subjects", URL):
        assert (
            await client.post(url, json={"name": "Test"}, headers={"Host": "external.example"})
        ).status_code == 403
        assert (
            await client.post(url, json={"name": "Test"}, headers={"Origin": "http://evil.example"})
        ).status_code == 403
    assert (await client.get(URL)).status_code == 405
    assert (await client.post("/api/auth/logout")).status_code == 403
    profile = (await client.get("/api/auth/me", headers=authorized_session.headers)).json()
    assert profile["local_mode"] and profile["id"] == str(LOCAL_USER_ID)
    assert (await client.get("/api/subjects")).json() == []
    async with (
        test_app.router.lifespan_context(test_app),
        streamable_http_client(URL, http_client=client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        tools = {t.name: t.annotations for t in (await session.list_tools()).tools}
        read_only = {
            "list_subjects",
            "list_materials",
            "get_material",
            "search_materials",
            "ask_materials",
            "list_deadlines",
            "export_calendar",
        }
        writes = {"create_subject", "upload_material", "create_deadline", "update_deadline"}
        assert tools.keys() == read_only | writes
        for name, hints in tools.items():
            assert hints and hints.readOnlyHint == (name in read_only)
            if name in writes:
                assert hints.destructiveHint == (name == "update_deadline")
        item = await session.call_tool("create_subject", {"name": "Local"})
        assert item.structuredContent
        assert (await client.get("/api/subjects")).json() == [item.structuredContent]
        subject_id = item.structuredContent["id"]
        deadline = await session.call_tool(
            "create_deadline",
            {"deadline": {"subject_id": subject_id, "title": "Project", "due_date": "2027-01-03"}},
        )
        assert deadline.structuredContent
        changed = await session.call_tool(
            "update_deadline",
            {
                "deadline_id": deadline.structuredContent["id"],
                "due_date": "2027-02-01",
                "status": "confirmed",
            },
        )
        assert changed.structuredContent
        assert (await session.call_tool("list_deadlines")).structuredContent == {
            "result": [changed.structuredContent]
        }
        calendar = await session.call_tool("export_calendar")
        assert "DTSTART;VALUE=DATE:20270201" in str(calendar.content)
    test_settings.local_no_auth = False
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await client.post(URL)).status_code == 401
    assert (await client.get("/api/subjects", headers=authorized_session.headers)).json() == [
        response.json()
    ]


async def test_mcp_materials(
    test_app: FastAPI,
    mcp_http: AsyncClient,
    authorized_session: AuthorizedSession,
    test_session_factory: TestSessionFactory,
    test_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = AsyncMock(return_value="In 1842 [1].")
    monkeypatch.setattr(material_qa, "generate_answer", model)
    mcp_http.headers.update(authorized_session.headers)
    subject = await mcp_http.post("/api/subjects", json={"name": "History"})
    params = {"subject_id": subject.json()["id"]}
    async with (
        test_app.router.lifespan_context(test_app),
        streamable_http_client(URL, http_client=mcp_http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        pdf = pdf_with_text(tmp_path / "source.pdf", "The Sundial was installed in 1842.", 2)
        upload = await session.call_tool(
            "upload_material",
            {**params, "filename": "lecture.pdf", "content_base64": base64.b64encode(pdf).decode()},
        )
        assert upload.structuredContent
        assert (await session.call_tool("list_materials", params)).structuredContent == {
            "result": [upload.structuredContent]
        }
        card = await session.call_tool("get_material", {"file_id": upload.structuredContent["id"]})
        assert card.structuredContent and card.structuredContent["file"] == upload.structuredContent
        assert await run_extraction(test_session_factory, test_settings.storage_path)
        result = await session.call_tool("search_materials", {**params, "query": "Sundial"})
        assert result.structuredContent
        source = result.structuredContent["sources"][0]
        assert source["page"] == 2 and "1842" in source["excerpt"]
        model.assert_not_awaited()
        answer = await session.call_tool(
            "ask_materials", {**params, "question": "When was the Sundial installed?"}
        )
        assert answer.structuredContent and answer.structuredContent["answer"] == "In 1842 [1]."
