import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.main import app
from app.security import expires_in
from studyhub_core.config import Settings, get_settings
from studyhub_core.db import Base, get_db
from studyhub_core.models import User, UserSession

TestSessionFactory = async_sessionmaker[AsyncSession]


class AuthorizedSession(NamedTuple):
    user: User
    token: str
    headers: dict[str, str]


AuthorizedSessionFactory = Callable[[str, str], Awaitable[AuthorizedSession]]


def pytest_configure() -> None:
    if os.environ.get("STUDYHUB_TEST_RUN") != "1":
        raise pytest.UsageError("Run tests with 'make pytest' to prepare the test database.")


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return get_settings().model_copy(update={"storage_path": tmp_path / "uploads"})


@pytest.fixture
def test_app() -> FastAPI:
    return app


@pytest.fixture
async def test_session_factory() -> AsyncGenerator[TestSessionFactory, None]:
    schema = f"studyhub_test_{uuid4().hex}"
    engine = create_async_engine(
        get_settings().database_url, execution_options={"schema_translate_map": {None: schema}}
    )
    try:
        async with engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
            await conn.run_sync(Base.metadata.create_all)
        try:
            yield async_sessionmaker(engine, expire_on_commit=False)
        finally:
            async with engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
    finally:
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
    async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as test_client:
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
