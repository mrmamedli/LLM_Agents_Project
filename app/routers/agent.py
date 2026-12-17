from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, status
from pydantic import BaseModel
from sqlalchemy import func, select

from app.routers.files import get_owned_file
from app.security import CurrentUser, DatabaseSession
from app.services.file_queue import enqueue
from studyhub_core.config import get_settings
from studyhub_core.models import Deadline
from studyhub_core.statuses import AgentStatus, FileStatus

router = APIRouter(prefix="/api/agent", tags=["Agent"])


class AgentRunRequest(BaseModel):
    file_id: uuid.UUID
    sync: bool = False


class AgentRunResponse(BaseModel):
    file_id: uuid.UUID
    status: AgentStatus
    run_id: str | None = None
    iterations: int | None = None
    tool_calls: int | None = None
    deadlines_saved: int | None = None
    summary_saved: bool | None = None
    error: str | None = None


@router.post(
    "/run",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AgentRunResponse,
    operation_id="runAgent",
)
async def run_agent(
    body: AgentRunRequest,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> AgentRunResponse:
    document = await get_owned_file(body.file_id, db, current_user.id, lock=True)
    if document.status == FileStatus.PROCESSING:
        return AgentRunResponse(file_id=document.id, status=AgentStatus.PROCESSING)
    await enqueue(db, document)
    await db.commit()
    if not body.sync:
        return AgentRunResponse(file_id=document.id, status=AgentStatus.QUEUED)

    # Leave room for the reverse proxy timeout. Never hold a connection during sleep.
    settings = get_settings()
    loop = asyncio.get_running_loop()
    until = loop.time() + settings.agent_sync_timeout_seconds
    while (remaining := until - loop.time()) > 0:
        await asyncio.sleep(min(remaining, settings.agent_poll_seconds))
        db.expire(document)
        document = await get_owned_file(body.file_id, db, current_user.id)
        if document.status in (FileStatus.PROCESSED, FileStatus.FAILED):
            break
        await db.commit()

    result = AgentRunResponse(
        file_id=document.id,
        status=AgentStatus.QUEUED
        if document.status == FileStatus.UPLOADED
        else AgentStatus(document.status),
        run_id=document.run_id.hex[:12] if document.run_id else None,
        error=document.error,
    )
    if document.status == FileStatus.PROCESSED:
        result.summary_saved = document.summary_text is not None
        result.deadlines_saved = await db.scalar(
            select(func.count())
            .select_from(Deadline)
            .where(Deadline.file_id == document.id, Deadline.is_manual.is_(False))
        )
    return result
