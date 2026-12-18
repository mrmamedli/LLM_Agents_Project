from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.security import hash_password, verify_password
from studyhub_core.config import Settings
from studyhub_core.models import User, UserSession
from tests.conftest import TestSessionFactory


@pytest.fixture(autouse=True)
def sent_verification_emails(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def record_email(message: EmailMessage, **kwargs: object) -> None:
        plain = message.get_body(("plain",))
        assert plain is not None
        (link,) = (line for line in plain.get_content().splitlines() if line.startswith("http"))
        sent.append((str(message["To"]), link))

    monkeypatch.setattr("app.services.mailer.aiosmtplib.send", record_email)
    return sent


async def get_user(email: str, test_session_factory: TestSessionFactory) -> User | None:
    async with test_session_factory() as db:
        return await db.scalar(select(User).where(User.email == email))


async def register(
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
    email: str = "student@example.com",
) -> User:
    response = await client.post(
        "/api/auth/register",
        json={"email": email, "password": "password123"},
    )
    assert response.status_code == 201
    user = await get_user(email.lower(), test_session_factory)
    assert user is not None
    return user


async def verify_registered_user(client: AsyncClient, user: User) -> None:
    assert user.verification_token is not None
    response = await client.post(
        "/api/auth/verify-email",
        json={"token": user.verification_token},
    )
    assert response.status_code == 204


async def test_register_hashes_password_and_rejects_duplicate_email(
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
    sent_verification_emails: list[tuple[str, str]],
) -> None:
    user = await register(client, test_session_factory, "Student@Example.COM")

    assert user.email == "student@example.com"
    assert user.password_hash != "password123"
    assert verify_password("password123", user.password_hash)
    assert user.verification_token is not None
    assert user.verification_token_expires_at is not None
    link = f"http://127.0.0.1:8080/#verify-email={user.verification_token}"
    assert sent_verification_emails == [(user.email, link)]

    duplicate = await client.post(
        "/api/auth/register",
        json={"email": "student@example.com", "password": "password123"},
    )
    assert duplicate.status_code == 409
    assert sent_verification_emails == [(user.email, link)]


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "untrusted.example", "Origin": "https://untrusted.example"},
        {"Origin": "https://untrusted.example"},
        {"Host": "localhost:8080@untrusted.example"},
    ],
)
async def test_untrusted_verification_url_does_not_create_account_or_rotate_token(
    headers: dict[str, str],
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
    sent_verification_emails: list[tuple[str, str]],
) -> None:
    email = "student@example.com"
    response = await client.post(
        "/api/auth/register", headers=headers, json={"email": email, "password": "password123"}
    )
    assert response.status_code == 400
    assert await get_user(email, test_session_factory) is None

    user = await register(client, test_session_factory)
    response = await client.post(
        "/api/auth/verification-token/refresh", headers=headers, json={"email": email}
    )
    assert response.status_code == 400
    assert len(sent_verification_emails) == 1
    await verify_registered_user(client, user)


async def test_register_auto_verifies_user_when_emails_are_disabled(
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
    test_settings: Settings,
    sent_verification_emails: list[tuple[str, str]],
) -> None:
    test_settings.emails_enabled = False
    client.base_url = "http://test"

    user = await register(client, test_session_factory)

    assert user.is_verified
    assert user.verification_token is None
    assert user.verification_token_expires_at is None
    assert sent_verification_emails == []
    login = await client.post(
        "/api/auth/login",
        json={"email": user.email, "password": "password123"},
    )
    assert login.status_code == 204


async def test_login_requires_valid_credentials_and_verified_email(
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
) -> None:
    user = await register(client, test_session_factory)

    wrong_password = await client.post(
        "/api/auth/login",
        json={"email": user.email, "password": "wrong-password"},
    )
    assert wrong_password.status_code == 401

    unverified = await client.post(
        "/api/auth/login",
        json={"email": user.email, "password": "password123"},
    )
    assert unverified.status_code == 403


async def test_verify_email_rejects_expired_token(
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
) -> None:
    user = await register(client, test_session_factory)
    assert user.verification_token is not None
    token = user.verification_token
    async with test_session_factory() as db:
        stored_user = await db.get(User, user.id)
        assert stored_user is not None
        stored_user.verification_token_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()

    response = await client.post("/api/auth/verify-email", json={"token": token})
    assert response.status_code == 400


async def test_refresh_rotates_token_without_disclosing_unknown_email(
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
    test_settings: Settings,
    sent_verification_emails: list[tuple[str, str]],
) -> None:
    user = await register(client, test_session_factory)
    old_token = user.verification_token
    assert old_token is not None

    test_settings.mcp_allowed_hosts = "studyhub.example, campus.example:8443"
    refreshed = await client.post(
        "/api/auth/verification-token/refresh",
        json={"email": user.email},
        headers={
            "Host": "campus.example:8443",
            "Origin": "https://campus.example:8443",
            "X-Forwarded-Host": "untrusted.example",
        },
    )
    unknown = await client.post(
        "/api/auth/verification-token/refresh",
        json={"email": "unknown@example.com"},
    )

    assert refreshed.status_code == unknown.status_code == 202
    updated_user = await get_user(user.email, test_session_factory)
    assert updated_user is not None
    assert updated_user.verification_token != old_token
    assert updated_user.verification_token is not None
    assert sent_verification_emails == [
        (user.email, f"http://127.0.0.1:8080/#verify-email={old_token}"),
        (
            user.email,
            f"https://campus.example:8443/#verify-email={updated_user.verification_token}",
        ),
    ]

    stale = await client.post("/api/auth/verify-email", json={"token": old_token})
    assert stale.status_code == 400
    await verify_registered_user(client, updated_user)
    reused = await client.post(
        "/api/auth/verify-email", json={"token": updated_user.verification_token}
    )
    assert reused.status_code == 400
    verified = await client.post(
        "/api/auth/verification-token/refresh",
        json={"email": user.email},
    )
    assert verified.status_code == 202
    assert len(sent_verification_emails) == 2


async def test_login_sets_httponly_cookie_and_logout_revokes_session(
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
) -> None:
    user = await register(client, test_session_factory)
    await verify_registered_user(client, user)

    login = await client.post(
        "/api/auth/login",
        json={"email": user.email, "password": "password123"},
    )
    assert login.status_code == 204
    assert "HttpOnly" in login.headers["set-cookie"]
    session_id = client.cookies.get("session_id")
    assert session_id is not None

    async with test_session_factory() as db:
        assert await db.get(UserSession, session_id) is not None

    logout = await client.post("/api/auth/logout")
    assert logout.status_code == 204
    assert "session_id=" in logout.headers["set-cookie"]
    async with test_session_factory() as db:
        assert await db.get(UserSession, session_id) is None

    assert (await client.post("/api/auth/logout")).status_code == 401


async def test_current_user_returns_session_owner(
    client: AsyncClient,
    test_session_factory: TestSessionFactory,
) -> None:
    user = await register(client, test_session_factory)
    await verify_registered_user(client, user)

    assert (await client.get("/api/auth/me")).status_code == 401

    login = await client.post(
        "/api/auth/login",
        json={"email": user.email, "password": "password123"},
    )
    assert login.status_code == 204

    response = await client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json() == {"id": str(user.id), "email": user.email}


def test_password_verification_rejects_invalid_hashes() -> None:
    password_hash = hash_password("password123")

    assert verify_password("password123", password_hash)
    assert not verify_password("wrong-password", password_hash)
    assert not verify_password("password123", "invalid")
    assert not verify_password("password123", "unknown$00$00")
