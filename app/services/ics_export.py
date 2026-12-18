from datetime import UTC, date, datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo

from icalendar import Calendar, Event

from app.schemas import DeadlineOut
from studyhub_core.config import get_settings
from studyhub_core.statuses import DeadlineStatus


def export_ics(deadlines: list[DeadlineOut], *, zone: ZoneInfo | None = None) -> bytes:
    """Build an iCalendar file. Deadlines without a valid date are skipped."""
    zone = zone or get_settings().calendar_timezone
    calendar = Calendar()
    calendar.add("prodid", "-//StudyHub//Deadlines//RU")
    calendar.add("version", "2.0")
    calendar.add("x-wr-calname", "StudyHub: дедлайны")

    for deadline in deadlines:
        event = _build_event(deadline, zone)
        if event is not None:
            calendar.add_component(event)
    return cast(bytes, calendar.to_ical())


def _parse_due(value: str, zone: ZoneInfo) -> date | datetime | None:
    try:
        if "T" in value:
            parsed = datetime.fromisoformat(value)
            return parsed.astimezone(zone) if parsed.tzinfo else parsed.replace(tzinfo=zone)
        return date.fromisoformat(value)
    except ValueError:
        return None


def _build_event(deadline: DeadlineOut, zone: ZoneInfo) -> Event | None:
    if not deadline.due_date:
        return None
    due = _parse_due(deadline.due_date, zone)
    if due is None:
        return None

    duration = (
        timedelta(minutes=get_settings().calendar_event_minutes)
        if isinstance(due, datetime)
        else timedelta(days=1)
    )
    event = Event()
    event.add("uid", f"deadline-{deadline.id}@studyhub")
    event.add("dtstamp", datetime.now(UTC))
    event.add("summary", deadline.title)
    event.add("dtstart", due)
    if isinstance(due, datetime):
        event.add("dtend", (due.astimezone(UTC) + duration).astimezone(zone))
    else:
        event.add("dtend", due + duration)
    event.add("description", _description(deadline))
    return event


def _description(deadline: DeadlineOut) -> str:
    lines: list[str] = []
    if deadline.requirements:
        lines.append("Требования:")
        lines.extend(f"- {requirement}" for requirement in deadline.requirements)
    if deadline.is_manual:
        lines.append("Добавлено вручную")
    elif deadline.source_start_ms is not None:
        seconds = deadline.source_start_ms // 1000
        lines.append(f"Источник: {seconds // 60}:{seconds % 60:02d}")
    elif deadline.source_page is not None:
        lines.append(f"Источник: стр. {deadline.source_page}")
    if deadline.status == DeadlineStatus.NEEDS_CONFIRMATION:
        note = f" (в документе: {deadline.date_note})" if deadline.date_note else ""
        lines.append(f"Дата требует подтверждения{note}")
    return "\n".join(lines)
