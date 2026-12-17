from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.orm import relationship as sqlalchemy_relationship

from studyhub_core.config import get_settings


class Base(DeclarativeBase):
    pass


def relationship(*args: Any, **kwargs: Any) -> Any:
    """Declare an ORM relationship that forbids implicit database queries."""
    kwargs.setdefault("lazy", "raise")
    return sqlalchemy_relationship(*args, **kwargs)


engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session
