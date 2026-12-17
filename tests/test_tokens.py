from uuid import UUID

from httpx import AsyncClient

from app.security import expires_in, token_digest
from studyhub_core.config import Settings
from studyhub_core.models import AccountToken
from tests.conftest import AuthorizedSession, AuthorizedSessionFactory, TestSessionFactory

URL = "/api/auth/tokens"
ME = "/api/auth/me"


async def test_personal_token_lifecycle(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    authorized_session_factory: AuthorizedSessionFactory,
    test_session_factory: TestSessionFactory,
) -> None:
    owner = authorized_session
    other = await authorized_session_factory("other@example.com", "other-session")
    response = await client.post(
        URL, headers=owner.headers, json={"name": " Codex ", "expires_in_days": 7}
    )
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    info = response.json()
    secret = info.pop("token")
    assert info["name"] == "Codex"
    assert set(info) == {"id", "name", "created_at", "expires_at"}
    assert (await client.get(URL, headers=owner.headers)).json() == [info]
    async with test_session_factory() as db:
        row = await db.get(AccountToken, UUID(info["id"]))
        assert row and row.user_id == owner.user.id
        assert row.digest == token_digest(secret) != secret
        assert abs((row.expires_at - row.created_at).total_seconds() - 7 * 86400) < 5
    auth = {"Authorization": f"Bearer {secret}"}
    assert (await client.get(ME, headers={**other.headers, **auth})).json()["id"] == str(
        owner.user.id
    )
    path = f"{URL}/{info['id']}"
    assert (await client.get(URL, headers=other.headers)).json() == []
    assert (await client.delete(path, headers=other.headers)).status_code == 404
    assert (await client.get(URL, headers=auth)).status_code == 403
    assert (await client.post(URL, headers=auth, json={"name": "another"})).status_code == 403
    assert (await client.delete(path, headers={**owner.headers, **auth})).status_code == 403
    assert (await client.post("/api/auth/logout", headers=auth)).status_code == 403
    assert (await client.get(ME, headers=auth)).status_code == 200
    assert (await client.delete(path, headers=owner.headers)).status_code == 204
    assert (await client.get(URL, headers=owner.headers)).json() == []
    revoked = await client.get(ME, headers={**owner.headers, **auth})
    assert revoked.status_code == 401
    assert revoked.headers["www-authenticate"] == "Bearer"


async def test_expiry_and_logout(
    client: AsyncClient,
    authorized_session: AuthorizedSession,
    test_session_factory: TestSessionFactory,
) -> None:
    headers = authorized_session.headers
    expired, active = [
        (await client.post(URL, headers=headers, json={"name": name})).json()
        for name in ("expired", "active")
    ]
    async with test_session_factory.begin() as db:
        row = await db.get(AccountToken, UUID(expired["id"]))
        assert row
        row.expires_at = expires_in(-1)
    assert (await client.post("/api/auth/logout", headers=headers)).status_code == 204
    for target in (ME, "/mcp"):
        response = await client.request(
            "GET" if target == ME else "POST",
            target,
            headers={"Authorization": f"Bearer {expired['token']}"},
        )
        assert response.status_code == 401
    assert (
        await client.get(ME, headers={"Authorization": f"Bearer {active['token']}"})
    ).status_code == 200


async def test_token_guards(
    client: AsyncClient, authorized_session: AuthorizedSession, test_settings: Settings
) -> None:
    assert (await client.get(URL)).status_code == 401
    headers = authorized_session.headers
    for value in (
        "Basic abc",
        "Bearer",
        "Bearer sh_pat_invalid",
        f"Bearer {authorized_session.token}",
    ):
        assert (
            await client.get(ME, headers={**headers, "Authorization": value})
        ).status_code == 401
    for payload in (
        {"name": " "},
        {"name": "x", "expires_in_days": 0},
        {"name": "x", "expires_in_days": 366},
    ):
        assert (await client.post(URL, headers=headers, json=payload)).status_code == 422
    cross_site = {**headers, "Origin": "https://other.example"}
    assert (await client.post(URL, headers=cross_site, json={"name": "x"})).status_code == 403
    test_settings.local_no_auth = True
    assert (await client.post(URL, headers=headers, json={"name": "x"})).status_code == 403
    assert (await client.get(URL, headers=headers)).status_code == 403
