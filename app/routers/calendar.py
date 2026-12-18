from uuid import UUID

from fastapi import APIRouter, Response
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.routers.common import CalendarZone
from app.schemas import DeadlineOut
from app.security import CurrentUser, DatabaseSession
from app.services.ics_export import export_ics
from studyhub_core.models import Deadline, Subject

router = APIRouter(tags=["Calendar"])


class CalendarResponse(Response):
    media_type = "text/calendar"


@router.get("/api/calendar.ics", response_class=CalendarResponse, operation_id="exportCalendar")
async def export_calendar(
    db: DatabaseSession,
    zone: CalendarZone,
    current_user: CurrentUser,
    subject_id: UUID | None = None,
) -> Response:
    statement = (
        select(Deadline)
        .join(Subject, Deadline.subject_id == Subject.id)
        .where(Subject.user_id == current_user.id)
        .options(selectinload(Deadline.related_files))
        .order_by(Deadline.id)
    )
    if subject_id is not None:
        statement = statement.where(Deadline.subject_id == subject_id)

    deadlines = list(await db.scalars(statement))
    content = export_ics(
        [DeadlineOut.from_deadline(deadline, zone) for deadline in deadlines], zone=zone
    )
    return CalendarResponse(
        content=content,
        headers={"Content-Disposition": 'attachment; filename="studyhub-deadlines.ics"'},
    )
