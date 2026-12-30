"""A browser fetches a file of its own accord, without our sign-in. So signed in it gets a
ticket, which it sends in a form, never in an address: those are logged. A ticket works once,
for five minutes, for the one kind of download it was made for (rows 156 and 159)."""

from __future__ import annotations

import hashlib
import secrets
import uuid

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.core.dependencies import get_redis
from app.models import User

TICKET_SECONDS = 300


class _Ticket[T: BaseModel](BaseModel):
    user_id: uuid.UUID
    session_version: int  # as in an access token: signing out everywhere ends it
    what: T


def _key(ticket: str, kind: type[BaseModel]) -> str:
    return f"download:ticket:{kind.__name__}:{hashlib.sha256(ticket.encode()).hexdigest()}"


async def make(user: User, what: BaseModel) -> str:
    ticket = secrets.token_urlsafe(32)
    held = _Ticket[BaseModel].model_construct(
        user_id=user.id, session_version=user.session_version, what=what
    )
    await get_redis().set(
        _key(ticket, type(what)),
        held.model_dump_json(serialize_as_any=True),
        ex=TICKET_SECONDS,
    )
    return ticket


async def use[T: BaseModel](
    db: AsyncSession, ticket: str, kind: type[T], *, closing: bool = False
) -> tuple[User, T] | None:
    """None the second time, and once they signed out everywhere or closed the account. With
    *closing*, somebody in the days before their account is erased may still use it."""
    found = await get_redis().getdel(_key(ticket, kind))
    if found is None:
        return None
    held = _Ticket[kind].model_validate_json(found)  # type: ignore[valid-type]
    user = await db.get(User, held.user_id)
    if user is None or user.session_version != held.session_version:
        return None
    state = deletion_state(user)
    if state != "active" and not (closing and state == "pending"):
        return None
    return user, held.what
