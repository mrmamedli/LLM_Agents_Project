"""Schedule file processing from API requests in the caller's transaction."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from studyhub_core.models import DocumentFile, StoredPassage
from studyhub_core.statuses import FileStatus, ProcessingStage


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
