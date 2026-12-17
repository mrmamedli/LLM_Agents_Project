"""Deadline replacement shared by the API and analysis worker."""

from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from studyhub_core.models import Deadline


async def clear_unedited_deadlines(db: AsyncSession, file_id: UUID) -> None:
    # The caller locks the file. PostgreSQL cascades the deletion to related-file links.
    await db.execute(
        delete(Deadline).where(
            Deadline.file_id == file_id,
            Deadline.is_manual.is_(False),
            Deadline.date_edited.is_(False),
        )
    )
