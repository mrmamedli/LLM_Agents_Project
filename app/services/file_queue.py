"""Each file is its own queue entry. No transaction spans extraction or inference."""

from datetime import datetime, timedelta
from typing import NamedTuple
from uuid import UUID, uuid4

from sqlalchemy import and_, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from app.config import get_settings
from app.models import DocumentFile, MaterialPassage, StoredPassage
from app.statuses import FileStatus, ProcessingStage

Sessions = async_sessionmaker[AsyncSession]


async def enqueue(db: AsyncSession, document: DocumentFile) -> None:
    """Reset a completed job under the caller's row lock."""
    cached = await db.scalar(
        select(select(StoredPassage.id).where(StoredPassage.file_id == document.id).exists())
    )
    document.processing_stage = ProcessingStage.ANALYSIS if cached else ProcessingStage.EXTRACTION
    document.status = FileStatus.UPLOADED
    document.error = None
    document.run_id = None
    document.lease_until = None
    document.attempts = 0


class Job(NamedTuple):
    file_id: UUID
    run_id: UUID
    stage: ProcessingStage

    def owned(self) -> ColumnElement[bool]:
        return and_(
            DocumentFile.id == self.file_id,
            DocumentFile.status == FileStatus.PROCESSING,
            DocumentFile.run_id == self.run_id,
            DocumentFile.processing_stage == self.stage,
            DocumentFile.lease_until > func.now(),
        )


async def _expires_at(db: AsyncSession) -> datetime:
    # Use the database clock, including when workers run on different machines.
    now = await db.scalar(select(func.now()))
    assert now is not None
    return now + timedelta(seconds=get_settings().worker_lease_seconds)


async def claim(sessions: Sessions, stage: ProcessingStage) -> Job | None:
    async with sessions.begin() as db:
        document = await db.scalar(
            select(DocumentFile)
            .where(
                DocumentFile.processing_stage == stage,
                DocumentFile.status.in_((FileStatus.UPLOADED, FileStatus.PROCESSING)),
                or_(DocumentFile.lease_until.is_(None), DocumentFile.lease_until <= func.now()),
            )
            .order_by(DocumentFile.created_at, DocumentFile.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if document is None:
            return None
        if document.attempts >= get_settings().worker_max_attempts:
            document.status = FileStatus.FAILED
            document.error = "Обработка прерывалась несколько раз. Запустите её повторно."
            document.lease_until = None
            return None
        document.run_id = uuid4()
        document.status = FileStatus.PROCESSING
        document.error = None
        document.attempts += 1
        document.lease_until = await _expires_at(db)
        return Job(document.id, document.run_id, stage)


async def renew(sessions: Sessions, job: Job) -> bool:
    async with sessions.begin() as db:
        renewed = await db.scalar(
            update(DocumentFile)
            .where(job.owned())
            .values(lease_until=await _expires_at(db))
            .returning(DocumentFile.id)
        )
        return renewed is not None


async def fail(sessions: Sessions, job: Job, message: str) -> None:
    async with sessions.begin() as db:
        await db.execute(
            update(DocumentFile)
            .where(job.owned())
            .values(status=FileStatus.FAILED, lease_until=None, error=message)
        )


async def publish_passages(sessions: Sessions, job: Job, passages: list[MaterialPassage]) -> None:
    # Release the extraction lease and publish the text to both chat and LLM atomically.
    async with sessions.begin() as db:
        owned = await db.scalar(
            update(DocumentFile)
            .where(job.owned())
            .values(
                processing_stage=ProcessingStage.ANALYSIS,
                run_id=None,
                lease_until=None,
                attempts=0,
            )
            .returning(DocumentFile.id)
        )
        if owned is not None:
            await db.execute(
                insert(StoredPassage),
                [
                    {"file_id": owned, "position": position, "content": passage}
                    for position, passage in enumerate(passages, start=1)
                ],
            )
