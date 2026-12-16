from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.config import Settings, get_settings
from app.db import Base, get_db
from app.main import app
from app.models import User, UserSession
from app.security import expires_in

TestSessionFactory = async_sessionmaker[AsyncSession]


class AuthorizedSession(NamedTuple):
    user: User
    token: str
    headers: dict[str, str]


AuthorizedSessionFactory = Callable[[str, str], Awaitable[AuthorizedSession]]


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return get_settings().model_copy(update={"storage_path": tmp_path / "uploads"})


@pytest.fixture
def test_app() -> FastAPI:
    return app


@pytest.fixture
async def test_session_factory() -> AsyncGenerator[TestSessionFactory, None]:
    url = get_settings().test_postgres_url
    schema = f"studyhub_test_{uuid4().hex}"
    if url:
        engine = create_async_engine(
            url.get_secret_value(), execution_options={"schema_translate_map": {None: schema}}
        )
    else:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            if url:
                await conn.execute(CreateSchema(schema))
            await conn.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        if url:
            async with engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True, if_exists=True))
        await engine.dispose()


@pytest.fixture
async def database(
    test_app: FastAPI, test_settings: Settings, test_session_factory: TestSessionFactory
) -> AsyncGenerator[None, None]:
    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with test_session_factory() as session:
            yield session

    def override_get_settings() -> Settings:
        return test_settings

    test_app.dependency_overrides[get_db] = override_get_db
    test_app.dependency_overrides[get_settings] = override_get_settings
    try:
        yield
    finally:
        test_app.dependency_overrides.clear()


@pytest.fixture
async def client(test_app: FastAPI, database: None) -> AsyncGenerator[AsyncClient, None]:
    del database
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as test_client:
        yield test_client


@pytest.fixture
def authorized_session_factory(
    test_session_factory: TestSessionFactory,
) -> AuthorizedSessionFactory:
    async def create(email: str, token: str) -> AuthorizedSession:
        async with test_session_factory() as db:
            user = User(email=email, password_hash="unused", is_verified=True)
            db.add(user)
            await db.flush()
            db.add(UserSession(id=token, user_id=user.id, expires_at=expires_in(3600)))
            await db.commit()
        return AuthorizedSession(
            user=user,
            token=token,
            headers={"Cookie": f"session_id={token}"},
        )

    return create


@pytest.fixture
async def authorized_session(
    authorized_session_factory: AuthorizedSessionFactory,
) -> AuthorizedSession:
    return await authorized_session_factory("student@example.com", "student-session")
