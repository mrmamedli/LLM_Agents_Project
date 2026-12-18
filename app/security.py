import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.routers.common import BearerCredentials, SessionId
from studyhub_core.config import Settings, get_settings
from studyhub_core.db import get_db
from studyhub_core.models import AccountToken, User, UserSession

LOCAL_USER_ID = UUID("ca3135cf-eb8e-4e56-93e9-03688b2f3eee")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
SESSION_COOKIE_NAME = "session_id"
TOKEN_PREFIX = "sh_pat_"
DatabaseSession = Annotated[AsyncSession, Depends(get_db)]


def is_local_host(host: str) -> bool:
    return any(
        host == h or (host.startswith(h + ":") and host[len(h) + 1 :].isdigit())
        for h in LOCAL_HOSTS
    )


def token_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, salt_hex, digest_hex = encoded.split("$", maxsplit=2)
        if algorithm != "scrypt":
            return False
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
        return hmac.compare_digest(actual.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def expires_in(seconds: int) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)


async def local_user(db: AsyncSession) -> User:
    user = await db.get(User, LOCAL_USER_ID)
    if user is None:
        # Never adopt an existing account by email. This hash cannot pass verify_password.
        user = User(
            id=LOCAL_USER_ID,
            email=f"local-{secrets.token_hex(16)}@studyhub.example.com",
            password_hash="disabled",
            is_verified=True,
        )
        db.add(user)
        try:
            await db.commit()
        except IntegrityError:
            # Another request may have created the profile concurrently.
            await db.rollback()
            user = await db.get(User, LOCAL_USER_ID)
            if user is None:
                raise
    return user


async def session_owner(db: AsyncSession, session_id: str | None) -> User:
    if session_id is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    user = await db.scalar(
        select(User)
        .join(UserSession)
        .where(UserSession.id == session_id, UserSession.expires_at > datetime.now(UTC))
    )
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
    return user


async def require_browser_user(
    request: Request,
    session_id: SessionId,
    db: DatabaseSession,
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    if settings.local_no_auth or "authorization" in request.headers:
        raise HTTPException(403, "Browser session required")
    return await session_owner(db, session_id)


BrowserUser = Annotated[User, Depends(require_browser_user)]


async def get_current_user(
    request: Request,
    bearer: BearerCredentials,
    session_id: SessionId,
    db: DatabaseSession,
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    if settings.local_no_auth:
        host = request.headers.get("host", "").lower()
        origin = request.headers.get("origin")
        if not is_local_host(host) or (
            origin and origin not in {f"http://{host}", f"https://{host}"}
        ):
            raise HTTPException(403, "Local requests only")
        return await local_user(db)

    # An explicit Authorization header always takes precedence over a cookie.
    if "authorization" in request.headers:
        if bearer and bearer.credentials.startswith(TOKEN_PREFIX):
            user = await db.scalar(
                select(User)
                .join(AccountToken)
                .where(
                    AccountToken.digest == token_digest(bearer.credentials),
                    AccountToken.expires_at > datetime.now(UTC),
                )
            )
            if user is not None:
                return user
        raise HTTPException(401, "Invalid token", headers={"WWW-Authenticate": "Bearer"})

    return await session_owner(db, session_id)


CurrentUser = Annotated[User, Depends(get_current_user)]
