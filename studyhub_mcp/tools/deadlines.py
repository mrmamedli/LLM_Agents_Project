from uuid import UUID

from pydantic import TypeAdapter

from app.schemas import DeadlineCreate, DeadlineOut, DeadlineUpdate
from studyhub_core.statuses import DeadlineStatus
from studyhub_mcp.client import request


def subject_filter(subject_id: UUID | None) -> dict[str, str]:
    return {"subject_id": str(subject_id)} if subject_id else {}


async def list_deadlines(subject_id: UUID | None = None) -> list[DeadlineOut]:
    """List deadlines, optionally filtered by subject."""
    response = await request("GET", "deadlines", params=subject_filter(subject_id))
    return TypeAdapter(list[DeadlineOut]).validate_json(response.content)


async def create_deadline(deadline: DeadlineCreate) -> DeadlineOut:
    """Create a manual deadline. Use an ISO date or date-time, or null if unknown."""
    response = await request("POST", "deadlines", payload=deadline)
    return DeadlineOut.model_validate_json(response.content)


async def update_deadline(
    deadline_id: UUID, due_date: str | None, status: DeadlineStatus
) -> DeadlineOut:
    """Replace both date and status. Passing null clears the date."""
    update = DeadlineUpdate(due_date=due_date, status=status)
    response = await request("PATCH", f"deadlines/{deadline_id}", payload=update)
    return DeadlineOut.model_validate_json(response.content)


async def export_calendar(subject_id: UUID | None = None) -> str:
    """Export dated deadlines as iCalendar text, optionally filtered by subject."""
    response = await request("GET", "calendar.ics", params=subject_filter(subject_id))
    return response.text
