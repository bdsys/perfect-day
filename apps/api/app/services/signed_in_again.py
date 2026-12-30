"""Proof that somebody has just given their password, or used Google, once more: asked for
before a whole diary leaves (row 159), because a device can be left signed in.

The page that asked holds the proof and sends it along. It isn't kept with the session, so
another window or device of theirs has to ask for its own."""

from __future__ import annotations

import hashlib
import secrets

from app.core.dependencies import get_redis
from app.models import User

SECONDS = 15 * 60


def _key(proof: str) -> str:
    return f"signed-in-again:{hashlib.sha256(proof.encode()).hexdigest()}"


def _whose(user: User) -> str:
    # The session version, as in an access token: signing out everywhere ends it.
    return f"{user.id}:{user.session_version}"


async def make(user: User) -> str:
    proof = secrets.token_urlsafe(32)
    await get_redis().set(_key(proof), _whose(user), ex=SECONDS)
    return proof


async def holds(user: User, proof: str) -> bool:
    found = await get_redis().get(_key(proof))
    if isinstance(found, bytes):
        found = found.decode()
    return bool(found == _whose(user))
