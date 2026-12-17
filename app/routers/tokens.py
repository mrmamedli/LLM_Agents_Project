from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select

from app.schemas import TokenCreate, TokenCreated, TokenInfo
from app.security import (
    TOKEN_PREFIX,
    BrowserUser,
    DatabaseSession,
    expires_in,
    new_token,
    token_digest,
)
from studyhub_core.models import AccountToken


async def token_request(request: Request, response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    if request.method != "GET":
        origin = request.headers.get("origin")
        host = request.headers.get("host")
        if origin and origin not in {f"https://{host}", f"http://{host}"}:
            raise HTTPException(403, "Invalid origin")
        if (
            request.method == "POST"
            and request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            raise HTTPException(415, "Expected JSON")


router = APIRouter(prefix="/api/auth/tokens", tags=["Auth"], dependencies=[Depends(token_request)])


@router.get("", operation_id="listAccountTokens")
async def list_tokens(db: DatabaseSession, user: BrowserUser) -> list[TokenInfo]:
    rows = await db.scalars(
        select(AccountToken)
        .where(AccountToken.user_id == user.id)
        .order_by(AccountToken.created_at.desc())
    )
    return [TokenInfo.model_validate(row) for row in rows]


@router.post("", status_code=201, operation_id="createApiToken")
async def create_token(
    payload: TokenCreate, db: DatabaseSession, user: BrowserUser
) -> TokenCreated:
    token = TOKEN_PREFIX + new_token()
    expiry = expires_in(payload.expires_in_days * 86400)
    item = AccountToken(
        user_id=user.id,
        name=payload.name,
        digest=token_digest(token),
        expires_at=expiry,
    )
    db.add(item)
    await db.commit()
    return TokenCreated(
        id=item.id,
        name=item.name,
        created_at=item.created_at,
        expires_at=expiry,
        token=token,
    )


@router.delete("/{token_id}", status_code=204, operation_id="revokeAccountToken")
async def revoke_token(token_id: UUID, db: DatabaseSession, user: BrowserUser) -> None:
    revoked = await db.scalar(
        delete(AccountToken)
        .where(AccountToken.user_id == user.id, AccountToken.id == token_id)
        .returning(AccountToken.id)
    )
    if revoked is None:
        raise HTTPException(404, "Token not found")
    await db.commit()
