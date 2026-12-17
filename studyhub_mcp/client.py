"""Request-scoped HTTP access to the StudyHub REST API."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar

import httpx
from fastapi import HTTPException, Request
from fastapi.security.utils import get_authorization_scheme_param
from pydantic import BaseModel

from app.security import SESSION_COOKIE_NAME

_client: ContextVar[httpx.AsyncClient] = ContextVar("studyhub_client")


@asynccontextmanager
async def authenticated_client(incoming: Request) -> AsyncIterator[None]:
    """Use a separate cookie jar for each stateless MCP request, including discovery."""
    headers = {"host": incoming.headers.get("host", "")}
    if "origin" in incoming.headers:
        headers["origin"] = incoming.headers["origin"]
    session_id = incoming.cookies.get(SESSION_COOKIE_NAME)
    if "authorization" in incoming.headers:
        scheme, token = get_authorization_scheme_param(incoming.headers["authorization"])
        session_id = token if scheme.lower() == "bearer" else None

    # ASGITransport keeps the REST validation and ownership checks in process.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=incoming.app),
        base_url="http://studyhub/api/",
        headers=headers,
        cookies={SESSION_COOKIE_NAME: session_id} if session_id else {},
    ) as client:
        context = _client.set(client)
        try:
            await request("GET", "auth/me")
            yield
        finally:
            _client.reset(context)


async def request(
    method: str,
    path: str,
    *,
    params: dict[str, str] | None = None,
    payload: BaseModel | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
) -> httpx.Response:
    response = await _client.get().request(
        method,
        path,
        params=params,
        json=payload.model_dump(mode="json") if payload is not None else None,
        files=files,
    )
    if response.is_success:
        return response
    if response.status_code in {400, 401, 403, 404, 409, 413, 415, 503}:
        detail = response.json().get("detail")
        if isinstance(detail, str):
            raise HTTPException(response.status_code, detail)
    if response.status_code == 422:
        raise HTTPException(422, "Invalid StudyHub request")
    raise HTTPException(502, "StudyHub API error")
