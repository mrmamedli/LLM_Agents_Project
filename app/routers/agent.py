from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select

from app.models import DocumentFile, Subject
from app.security import CurrentUser, DatabaseSession
from app.services.processing import process_file

router = APIRouter(prefix="/api/agent", tags=["Agent"])


class AgentRunRequest(BaseModel):
    file_id: uuid.UUID
    sync: bool = False


class AgentRunResponse(BaseModel):
    file_id: uuid.UUID
    status: str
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
    background_tasks: BackgroundTasks,
    db: DatabaseSession,
    current_user: CurrentUser,
) -> AgentRunResponse:
    f = await db.scalar(
        select(DocumentFile)
        .join(Subject)
        .where(DocumentFile.id == body.file_id, Subject.user_id == current_user.id)
        .with_for_update(of=DocumentFile)
    )
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")

    if f.status == "processing":
        return AgentRunResponse(file_id=f.id, status="processing")
    f.status = "uploaded"
    f.error = None
    await db.commit()

    if body.sync:
        result = await process_file(f.id)
        return AgentRunResponse.model_validate({"file_id": f.id, **result})

    background_tasks.add_task(process_file, f.id)
    return AgentRunResponse(file_id=f.id, status="queued")
