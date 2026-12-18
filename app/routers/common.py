from typing import Annotated, NoReturn
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, HTTPException, Query, Security, status
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer

from studyhub_core.config import Settings, get_settings

cookie_scheme = APIKeyCookie(name="session_id", scheme_name="CookieAuth", auto_error=False)
SessionId = Annotated[str | None, Security(cookie_scheme)]
bearer_scheme = HTTPBearer(scheme_name="BearerAuth", auto_error=False)
BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)]


def not_implemented() -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="This endpoint is not implemented yet",
    )


async def calendar_zone(
    settings: Annotated[Settings, Depends(get_settings)],
    timezone: Annotated[str | None, Query(max_length=128)] = None,
) -> ZoneInfo:
    if timezone is None:
        return settings.calendar_timezone
    try:
        return ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise HTTPException(422, "Invalid timezone") from error


CalendarZone = Annotated[ZoneInfo, Depends(calendar_zone)]
