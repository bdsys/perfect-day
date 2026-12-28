"""Recording that an account accepted the terms, the privacy policy and the AI agreement
(rows 112 and 133). Which changes ask again: app/core/agreement.py."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agreement import accepted_version, ai_allowed, latest_version, must_agree
from app.core.ai_agreement import AI_TERMS_VERSION
from app.core.auth import lock_user
from app.models import AgreementAcceptance, User


def keep_acceptance(
    db: AsyncSession, user: User, version: int, terms_version: str | None, at: datetime
) -> None:
    db.add(
        AgreementAcceptance(
            user_id=user.id, change_version=version, terms_version=terms_version, accepted_at=at
        )
    )


async def accept(db: AsyncSession, user_id: uuid.UUID, shown: int, now: datetime) -> bool:
    """Record the acceptance of everything up to change *shown*, the newest the person was
    shown: one that came out since asks again. True when the AI may be used from now on and
    couldn't before.

    Accepting what is accepted already changes nothing, so a double click or a second tab
    keeps the first time.
    """
    user = await lock_user(db, user_id)
    if user is None or not must_agree(user):
        return False
    version = min(shown, latest_version())
    first_at = user.ai_agreed_at
    if first_at is not None:
        if accepted_version(user) >= version:
            return False
        if not await db.scalar(select(exists().where(AgreementAcceptance.user_id == user_id))):
            # Agreed before acceptances were kept: only `users` knew.
            keep_acceptance(
                db, user, accepted_version(user), user.ai_agreement_version, first_at
            )

    ai_before = ai_allowed(user)
    user.agreed_change = version
    user.ai_agreed_at = first_at or now
    opened = ai_allowed(user) and not ai_before
    if opened or first_at is None:
        # Since when the AI may be used, not the latest acceptance: the catch-up of skipped
        # drafts (ai_catch_up.py) goes by it, and has nothing to do when none were skipped.
        user.ai_agreed_at = now
        user.ai_agreement_version = AI_TERMS_VERSION
    keep_acceptance(db, user, version, AI_TERMS_VERSION, now)
    return opened
